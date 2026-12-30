# Ifold Estate heating oil prices

Public page: **https://oil.ifold.estate**

Twice a day a GitHub Actions job (`.github/workflows/check-prices.yml`) fetches
heating kerosene quotes for postcode RH14 0UG from suppliers that publish prices
without a login, and appends them to `data/history.json`. `index.html` is a
static page that reads that file and shows the latest quotes, the cheapest
options (including smaller, road-friendly tankers) and a price trend.

Suppliers: HomeFuels Direct, Bell Fuels, Northover Energy, BoilerJuice.
Northover has a daily quote limit, so it is skipped once it has prices for the day.
Quantities: 500 L and 1000 L. Totals include 5% VAT and any service charge.

## Run it

- Manually: **Actions → Check oil prices → Run workflow**.
- Locally: `pip install -r scraper/requirements.txt && QUOTE_EMAIL=you@example.com python scraper/scrape.py`

`QUOTE_EMAIL` (a repository secret) is the address entered on quote forms that
require one (Northover, BoilerJuice, TankTopper). Without it those suppliers are skipped.

`OILCLUB_USER` / `OILCLUB_PASS` (secrets) let the scraper sign in to The Oil Club
between Friday afternoon and Monday 11:30 and compare the members' weekly rate
with the public quotes. **The rate is never saved or logged** (this repo and its
Actions logs are public): only a yes/no flag per quantity and the order deadline
go into `data/history.json` as `oil_club`. See `scraper/oilclub.py`.

## Data

`data/history.json` → `{ rows: [...], runs: [...], updated }`. Each row:
`run_at, supplier, tanker, litres, ppl_ex_vat, total_gbp, eff_ppl, delivery, kind, note`.
`eff_ppl` is the all-in pence per litre (total ÷ litres). `runs` records each
check and any supplier that failed.

Prices are for information only; check with the supplier before ordering.
