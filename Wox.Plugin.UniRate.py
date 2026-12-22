# {
#   "Id": "a17f5ead-bdf9-4d28-a5bc-afb70cd4d25c",
#   "Name": "UniRate Currency Converter",
#   "Author": "UniRate API",
#   "Version": "0.1.0",
#   "MinWoxVersion": "2.4.2",
#   "Runtime": "PYTHON",
#   "Website": "https://unirateapi.com",
#   "Description": "Convert between 170+ currencies and crypto with live UniRate rates, and look up EU VAT rates, right from Wox.",
#   "Icon": "svg:<svg xmlns='http://www.w3.org/2000/svg' width='64' height='64' viewBox='0 0 64 64'><rect width='64' height='64' rx='14' fill='#1E5EFF'/><path d='M18 24h24l-6-6M46 40H22l6 6' fill='none' stroke='#FFFFFF' stroke-width='5' stroke-linecap='round' stroke-linejoin='round'/></svg>",
#   "TriggerKeywords": ["fx"],
#   "SupportedOS": ["Windows", "Linux", "Darwin"],
#   "Commands": [
#     {"Command": "vat", "Description": "EU VAT rates by country"}
#   ],
#   "Features": [
#     {"Name": "debounce", "Params": {"IntervalMs": 300}}
#   ],
#   "SettingDefinitions": [
#     {
#       "Type": "password",
#       "Value": {
#         "Key": "api_key",
#         "Label": "UniRate API key",
#         "DefaultValue": "",
#         "Tooltip": "Get a free key at https://unirateapi.com",
#         "Validators": [{"Type": "not_empty", "Value": {}}],
#         "Style": {"Width": 400}
#       },
#       "IsPlatformSpecific": false
#     },
#     {
#       "Type": "textbox",
#       "Value": {
#         "Key": "targets",
#         "Label": "Default target currencies",
#         "DefaultValue": "EUR,GBP,JPY,CAD,AUD,CHF,CNY,INR,BTC",
#         "Tooltip": "Shown when you type only an amount and a source currency, e.g. fx 100 usd",
#         "Style": {"Width": 400}
#       },
#       "IsPlatformSpecific": false
#     },
#     {
#       "Type": "label",
#       "Value": {
#         "Content": "The free UniRate plan covers current rates, conversion and EU VAT rates. Help: https://unirateapi.com"
#       }
#     }
#   ],
#   "QueryRequirements": {
#     "AnyQuery": [
#       {
#         "SettingKey": "api_key",
#         "Validators": [{"Type": "not_empty", "Value": {}}],
#         "Message": "Paste your free UniRate API key (https://unirateapi.com) in the plugin settings."
#       }
#     ],
#     "QueryWithoutCommand": [],
#     "QueryWithCommand": {}
#   }
# }

"""UniRate Currency Converter for Wox.

A single-file Python plugin. Rates come from the UniRate API
(https://unirateapi.com) with the user's own free API key. Only the Python
standard library is used.

Query grammar, after the trigger keyword "fx":

    100 usd eur          100 US dollars in euros
    100 usd to eur       the same ("to" and "in" are optional)
    usd eur              one US dollar in euros
    100 usd              100 US dollars in the default target currencies
    vat [country]        EU VAT rates, optionally filtered by name or code

Rates for a base currency are fetched with one call and reused for ten
minutes, so typing does not use up the key's request quota.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

from wox_plugin import (
    ActionContext,
    Context,
    CopyParams,
    CopyType,
    PluginInitParams,
    Query,
    QueryResponse,
    QueryType,
    Result,
    ResultAction,
    WoxImage,
)

VERSION = "0.1.0"
API_BASE = "https://api.unirateapi.com"
USER_AGENT = "unirate-wox/" + VERSION
SIGNUP_URL = "https://unirateapi.com"
TIMEOUT = 15
RATES_TTL = 600.0
DEFAULT_TARGETS = "EUR,GBP,JPY,CAD,AUD,CHF,CNY,INR,BTC"

ICON = WoxImage.new_svg(
    "<svg xmlns='http://www.w3.org/2000/svg' width='64' height='64' viewBox='0 0 64 64'>"
    "<rect width='64' height='64' rx='14' fill='#1E5EFF'/>"
    "<path d='M18 24h24l-6-6M46 40H22l6 6' fill='none' stroke='#FFFFFF' stroke-width='5' "
    "stroke-linecap='round' stroke-linejoin='round'/></svg>"
)
ICON_COPY = WoxImage.new_svg(
    '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" fill="none" '
    'stroke="var(--wox-theme-icon-color)" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
    '<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2"/></svg>'
)

CODE = r"[A-Za-z0-9_]{1,12}"
QUERY_RE = re.compile(
    r"^\s*(?:(?P<amount>[0-9][0-9,_ ]*(?:\.[0-9]+)?)\s*)?(?P<src>" + CODE + r")"
    r"(?:\s+(?:to|in|into|=)?\s*(?P<dst>" + CODE + r"))?\s*$",
    re.IGNORECASE,
)


class UniRateError(Exception):
    def __init__(self, message: str, status: int = 0) -> None:
        super().__init__(message)
        self.message = message
        self.status = status


def parse_query(text: str) -> Optional[Tuple[float, str, Optional[str]]]:
    """Return (amount, source, target or None) or None when the text is not a conversion."""
    match = QUERY_RE.match(text or "")
    if not match:
        return None
    raw_amount = match.group("amount")
    amount = 1.0
    if raw_amount:
        try:
            amount = float(re.sub(r"[,_ ]", "", raw_amount))
        except ValueError:
            return None
    src = match.group("src").upper()
    dst = match.group("dst")
    if src.isdigit():
        return None
    return amount, src, dst.upper() if dst else None


def parse_targets(text: str) -> List[str]:
    seen: List[str] = []
    for code in re.split(r"[\s,;]+", text or ""):
        code = code.strip().upper()
        if code and re.fullmatch(CODE, code) and code not in seen:
            seen.append(code)
    return seen


def format_number(value: float) -> str:
    """Two decimals for normal amounts, more significant digits for tiny ones (crypto)."""
    if value == 0:
        return "0"
    if abs(value) >= 1:
        return "{:,.2f}".format(value)
    return "{:.6g}".format(value)


def plain_number(value: float) -> str:
    """The number as it is copied to the clipboard: no thousands separators."""
    return format_number(value).replace(",", "")


class Client:
    """Every call to UniRate goes through here."""

    def __init__(self, api_key: str, base: str = API_BASE, opener: Any = None) -> None:
        self.api_key = (api_key or "").strip()
        self.base = base.rstrip("/")
        self.opener = opener or urllib.request.urlopen

    def rates(self, base: str) -> Dict[str, float]:
        root = self._get("/api/rates", {"from": base})
        rates = root.get("rates")
        if not isinstance(rates, dict):
            raise UniRateError("UniRate sent an unexpected answer.")
        out: Dict[str, float] = {}
        for code, value in rates.items():
            try:
                out[str(code).upper()] = float(value)
            except (TypeError, ValueError):
                continue
        return out

    def vat_rates(self) -> List[dict]:
        root = self._get("/api/vat/rates", {})
        rows = root.get("vat_rates")
        if not isinstance(rows, dict):
            raise UniRateError("UniRate sent an unexpected answer.")
        return sorted((r for r in rows.values() if isinstance(r, dict)), key=lambda r: str(r.get("country_name", "")))

    def _get(self, path: str, params: Dict[str, str]) -> dict:
        if not self.api_key:
            raise UniRateError("Add your free UniRate API key in the plugin settings.")
        query = dict(params)
        query["api_key"] = self.api_key
        url = self.base + path + "?" + urllib.parse.urlencode(query)
        request = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": USER_AGENT})
        try:
            with self.opener(request, timeout=TIMEOUT) as response:
                status = getattr(response, "status", 200)
                text = response.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            status = e.code
            text = e.read().decode("utf-8", "replace") if e.fp else ""
        except Exception:
            raise UniRateError("UniRate did not answer. Check your connection.")

        try:
            root = json.loads(text) if text.strip() else {}
        except ValueError:
            root = None
        error = root.get("error") if isinstance(root, dict) else None

        if status == 401:
            raise UniRateError("UniRate does not accept this API key. Paste a new one in the plugin settings.", status)
        if status == 403:
            raise UniRateError(error or "This needs a UniRate Pro plan.", status)
        if status == 404:
            raise UniRateError(error or "Currency not found.", status)
        if status == 429:
            raise UniRateError("Your UniRate key reached its rate limit. Try again in a minute.", status)
        if status >= 400 or not isinstance(root, dict):
            raise UniRateError(error or "UniRate answered with status %d." % status, status)
        return root


class UniRatePlugin:
    def __init__(self) -> None:
        self.api: Any = None
        self.api_key = ""
        self.targets = parse_targets(DEFAULT_TARGETS)
        self.cache: Dict[str, Tuple[float, Any]] = {}
        self.client_factory = Client

    async def init(self, ctx: Context, params: PluginInitParams) -> None:
        self.api = params.api
        self.api_key = (await self.api.get_setting(ctx, "api_key") or "").strip()
        self.targets = parse_targets(await self.api.get_setting(ctx, "targets") or DEFAULT_TARGETS)
        await self.api.on_setting_changed(ctx, self._on_setting_changed)

    async def _on_setting_changed(self, ctx: Context, key: str, value: str) -> None:
        if key == "api_key":
            self.api_key = (value or "").strip()
            self.cache.clear()
        elif key == "targets":
            self.targets = parse_targets(value or DEFAULT_TARGETS)

    # data -----------------------------------------------------------------

    async def _cached(self, key: str, fetch: Any) -> Any:
        hit = self.cache.get(key)
        now = time.monotonic()
        if hit and now - hit[0] < RATES_TTL:
            return hit[1]
        value = await asyncio.to_thread(fetch)
        self.cache[key] = (now, value)
        return value

    async def _rates(self, base: str) -> Dict[str, float]:
        client = self.client_factory(self.api_key)
        return await self._cached("rates:" + base, lambda: client.rates(base))

    async def _vat(self) -> List[dict]:
        client = self.client_factory(self.api_key)
        return await self._cached("vat", client.vat_rates)

    # query ----------------------------------------------------------------

    async def query(self, ctx: Context, query: Query) -> QueryResponse:
        if query.type != QueryType.INPUT:
            return QueryResponse(results=[])
        command = (query.command or "").strip().lower()
        search = (query.search or "").strip()
        if not command and search.lower().split(" ")[0] == "vat":
            command, search = "vat", search[3:].strip()
        try:
            if command == "vat":
                rows = await self._vat_rows(search)
            elif not search:
                rows = self._help_rows()
            else:
                rows = await self._convert_rows(search)
        except UniRateError as e:
            rows = [self._row(e.message, "UniRate API · " + SIGNUP_URL)]
        except Exception as e:  # a traceback must never reach the user
            rows = [self._row("Something went wrong", str(e) or e.__class__.__name__)]
        return QueryResponse(results=self._ranked(rows))

    async def _convert_rows(self, search: str) -> List[Result]:
        parsed = parse_query(search)
        if parsed is None:
            return [self._row("Type an amount and two currencies", "for example: fx 100 usd eur")]
        amount, src, dst = parsed
        rates = await self._rates(src)
        targets = [dst] if dst else [t for t in self.targets if t != src]
        rows: List[Result] = []
        for code in targets:
            rate = rates.get(code)
            if rate is None:
                rows.append(self._row("%s is not a currency UniRate knows" % code, "Check the code, e.g. EUR, JPY, BTC"))
                continue
            value = amount * rate
            title = "%s %s = %s %s" % (format_number(amount), src, format_number(value), code)
            subtitle = "1 %s = %s %s · Enter copies %s" % (src, format_number(rate), code, plain_number(value))
            rows.append(self._row(title, subtitle, [self._copy(plain_number(value), "Copy the amount", True),
                                                    self._copy(title, "Copy the whole line")]))
        return rows

    async def _vat_rows(self, search: str) -> List[Result]:
        needle = search.lower()
        rows = []
        for r in await self._vat():
            name = str(r.get("country_name", ""))
            code = str(r.get("country_code", ""))
            if needle and needle not in name.lower() and needle != code.lower():
                continue
            rate = r.get("vat_rate")
            text = "%s%%" % format_number(float(rate)).rstrip("0").rstrip(".") if rate is not None else "?"
            rows.append(self._row("%s: %s" % (name, text), "Standard VAT rate · %s" % code,
                                  [self._copy(text.rstrip("%"), "Copy the rate", True)]))
        if not rows:
            rows.append(self._row("No EU country matches \"%s\"" % search, "Try a country name or a code like DE"))
        return rows

    def _help_rows(self) -> List[Result]:
        return [
            self._row("fx 100 usd eur", "Convert an amount between two currencies"),
            self._row("fx 100 usd", "Convert into your default currencies (" + ", ".join(self.targets) + ")"),
            self._row("fx vat germany", "Standard EU VAT rates"),
        ]

    # result helpers -------------------------------------------------------

    def _row(self, title: str, subtitle: str = "", actions: Optional[List[ResultAction]] = None) -> Result:
        return Result(title=title, sub_title=subtitle, icon=ICON, actions=actions or [])

    @staticmethod
    def _ranked(rows: List[Result]) -> List[Result]:
        # Wox sorts by score. Keep the order the plugin chose.
        total = len(rows)
        for i, r in enumerate(rows):
            r.score = 1000 + (total - i) * 10
        return rows

    def _copy(self, text: str, name: str, default: bool = False) -> ResultAction:
        async def run(ctx: Context, _: ActionContext) -> None:
            await self.api.copy(ctx, CopyParams(type=CopyType.TEXT, text=text))
        return ResultAction(name=name, icon=ICON_COPY, action=run, is_default=default)


plugin = UniRatePlugin()
