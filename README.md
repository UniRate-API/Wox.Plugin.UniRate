# UniRate Currency Converter for Wox

Convert money between 170+ currencies and popular crypto assets, and look up EU VAT rates, from the [Wox](https://github.com/Wox-launcher/Wox) launcher. Rates come from the [UniRate API](https://unirateapi.com). The free plan is enough for this plugin.

<img src="images/app.svg" width="64" alt="UniRate icon">

## Usage

Trigger keyword: `fx`

| You type | You get |
|---|---|
| `fx 100 usd eur` | 100 US dollars in euros |
| `fx 100 usd to jpy` | same, `to` / `in` are optional |
| `fx usd gbp` | the rate for one unit |
| `fx 0.5 btc usd` | crypto works too |
| `fx 250 eur` | 250 euros in your default currencies |
| `fx vat` | standard VAT rate of every EU country |
| `fx vat germany` / `fx vat de` | one country |

Enter copies the converted amount (no thousands separators, ready to paste). The action panel can also copy the whole line.

## Setup

1. Install the plugin from the Wox plugin store (search for "UniRate").
2. Get a free API key at [unirateapi.com](https://unirateapi.com).
3. Open Wox settings → Plugins → UniRate Currency Converter and paste the key.
4. Optional: change the default target currencies (comma-separated, default `EUR,GBP,JPY,CAD,AUD,CHF,CNY,INR,BTC`).

## How it works

- One file, `Wox.Plugin.UniRate.py`, Python standard library only (no packages to install).
- All rates for a base currency come from one `GET /api/rates` call and are reused for 10 minutes, so typing does not burn through your request quota. Wox's debounce (300 ms) keeps requests down further.
- Your key is sent only to `api.unirateapi.com`, as the `api_key` query parameter over HTTPS.
- Errors (bad key, unknown currency, rate limit, no network) show up as a result row, never as a traceback.

API docs: [unirateapi.com](https://unirateapi.com).

## Development

```sh
pip install --no-deps wox-plugin==0.0.111   # test-only: the real SDK types
python -m unittest discover -s tests -v
FORCE_FAIL=1 python -m unittest discover -s tests   # must fail (negative control)
UNIRATE_LIVE=1 UNIRATE_API_KEY=... python -m unittest discover -s tests   # live free-tier check
```

## License

MIT
