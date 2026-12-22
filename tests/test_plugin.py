"""Offline tests for Wox.Plugin.UniRate.py against the real wox_plugin SDK types.

Run: python -m unittest discover -s tests
Set UNIRATE_LIVE=1 and UNIRATE_API_KEY to also run the live free-tier check.
Set FORCE_FAIL=1 to prove the harness fails closed.
"""

import asyncio
import importlib.util
import io
import json
import os
import pathlib
import unittest
import urllib.error

from wox_plugin import Context, CopyType, Query, QueryEnv, QueryType, Selection

ROOT = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("unirate_wox", ROOT / "Wox.Plugin.UniRate.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


class FakeResponse(io.BytesIO):
    def __init__(self, body, status=200):
        super().__init__(json.dumps(body).encode())
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def opener_for(routes, calls):
    def opener(request, timeout=None):
        calls.append(request.full_url)
        for path, (status, body) in routes.items():
            if path in request.full_url:
                if status >= 400:
                    raise urllib.error.HTTPError(request.full_url, status, "err", {}, io.BytesIO(json.dumps(body).encode()))
                return FakeResponse(body, status)
        raise AssertionError("unexpected url " + request.full_url)
    return opener


RATES = {"amount": 1.0, "base": "USD", "rates": {"EUR": 0.9, "GBP": 0.8, "JPY": 150.5, "BTC": 0.00001, "USD": 1.0}}
VAT = {"date": "2026-01-22", "vat_rates": {
    "DE": {"country_code": "DE", "country_name": "Germany", "vat_rate": 19.0},
    "FI": {"country_code": "FI", "country_name": "Finland", "vat_rate": 25.5},
}}


class FakeAPI:
    def __init__(self, settings):
        self.settings = settings
        self.copied = []

    async def get_setting(self, ctx, key):
        return self.settings.get(key, "")

    async def on_setting_changed(self, ctx, cb):
        self.cb = cb

    async def copy(self, ctx, params):
        self.copied.append((params.type, params.text))


def make_query(search, command=""):
    return Query(id="1", type=QueryType.INPUT, raw_query="fx " + search, selection=Selection(type=None),
                 env=QueryEnv(), trigger_keyword="fx", command=command, search=search)


class PluginTest(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.routes = {"/api/rates": (200, RATES), "/api/vat/rates": (200, VAT)}
        self.plugin = mod.UniRatePlugin()
        opener = opener_for(self.routes, self.calls)
        self.plugin.client_factory = lambda key: mod.Client(key, opener=opener)
        self.api = FakeAPI({"api_key": "k123", "targets": "eur, gbp,JPY"})
        params = type("P", (), {"api": self.api})()
        asyncio.run(self.plugin.init(Context(), params))

    def run_query(self, search, command=""):
        return asyncio.run(self.plugin.query(Context(), make_query(search, command))).results

    def test_force_fail_control(self):
        if os.environ.get("FORCE_FAIL") == "1":
            self.fail("forced failure (negative control)")

    def test_parse(self):
        self.assertEqual(mod.parse_query("100 usd eur"), (100.0, "USD", "EUR"))
        self.assertEqual(mod.parse_query("1,250.5 usd to jpy"), (1250.5, "USD", "JPY"))
        self.assertEqual(mod.parse_query("usd eur"), (1.0, "USD", "EUR"))
        self.assertEqual(mod.parse_query("20 gbp"), (20.0, "GBP", None))
        self.assertEqual(mod.parse_query("0.5btc in usd"), (0.5, "BTC", "USD"))
        self.assertIsNone(mod.parse_query("hello there world"))
        self.assertIsNone(mod.parse_query("100"))

    def test_targets_and_format(self):
        self.assertEqual(mod.parse_targets("eur, gbp,,JPY eur"), ["EUR", "GBP", "JPY"])
        self.assertEqual(mod.format_number(1234.5), "1,234.50")
        self.assertEqual(mod.plain_number(1234.5), "1234.50")
        self.assertEqual(mod.format_number(0.0000123456), "1.23456e-05")
        self.assertEqual(mod.format_number(0.5), "0.5")

    def test_convert_pair(self):
        rows = self.run_query("100 usd eur")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].title, "100.00 USD = 90.00 EUR")
        self.assertTrue(rows[0].sub_title.startswith("1 USD = 0.9 EUR"))
        self.assertIn("api_key=k123", self.calls[0])
        self.assertIn("from=USD", self.calls[0])
        default = [a for a in rows[0].actions if a.is_default]
        self.assertEqual(len(default), 1)
        asyncio.run(default[0].action(Context(), None))
        self.assertEqual(self.api.copied, [(CopyType.TEXT, "90.00")])

    def test_default_targets_and_cache(self):
        rows = self.run_query("10 usd")
        self.assertEqual([r.title for r in rows], ["10.00 USD = 9.00 EUR", "10.00 USD = 8.00 GBP", "10.00 USD = 1,505.00 JPY"])
        self.assertGreater(rows[0].score, rows[1].score)
        self.run_query("20 usd jpy")
        self.assertEqual(len(self.calls), 1, "rates for a base are cached")

    def test_unknown_target(self):
        rows = self.run_query("5 usd xyz")
        self.assertIn("XYZ is not a currency", rows[0].title)

    def test_help_and_bad_input(self):
        self.assertEqual(len(self.run_query("")), 3)
        self.assertIn("Type an amount", self.run_query("what is this")[0].title)
        self.assertEqual(self.calls, [])

    def test_vat(self):
        rows = self.run_query("", command="vat")
        self.assertEqual([r.title for r in rows], ["Finland: 25.5%", "Germany: 19%"])
        rows = self.run_query("vat de")
        self.assertEqual([r.title for r in rows], ["Germany: 19%"])
        self.assertIn("No EU country", self.run_query("narnia", command="vat")[0].title)

    def test_errors(self):
        self.routes["/api/rates"] = (401, {"error": "Invalid API key"})
        self.assertIn("does not accept this API key", self.run_query("1 usd eur")[0].title)
        self.routes["/api/rates"] = (404, {"error": "Currency QQQ not found"})
        self.assertEqual(self.run_query("1 qqq eur")[0].title, "Currency QQQ not found")
        self.routes["/api/rates"] = (429, {})
        self.assertIn("rate limit", self.run_query("1 eur usd")[0].title)

    def test_missing_key(self):
        self.plugin.api_key = ""
        self.assertIn("Add your free UniRate API key", self.run_query("1 usd eur")[0].title)
        self.assertEqual(self.calls, [])

    def test_setting_change_clears_cache(self):
        self.run_query("1 usd eur")
        asyncio.run(self.api.cb(Context(), "api_key", "new"))
        asyncio.run(self.api.cb(Context(), "targets", "chf"))
        self.assertEqual(self.plugin.targets, ["CHF"])
        self.run_query("1 usd eur")
        self.assertEqual(len(self.calls), 2)
        self.assertIn("api_key=new", self.calls[1])

    @unittest.skipUnless(os.environ.get("UNIRATE_LIVE") == "1", "live test")
    def test_live_free_tier(self):
        client = mod.Client(os.environ["UNIRATE_API_KEY"])
        rates = client.rates("USD")
        self.assertGreater(rates["EUR"], 0)
        self.assertTrue(any(r["country_code"] == "DE" for r in client.vat_rates()))


if __name__ == "__main__":
    unittest.main()
