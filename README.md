# Atlantis Cockpit

A static risk-dashboard prototype, served by GitHub Pages.

- **Public market data** (`data/public_market.csv`) is real: FRED (St. Louis Fed) and
  RBA table F2. A GitHub Actions job refreshes it each morning
  (`.github/workflows/refresh-public-data.yml`, script `scripts/fetch_public_data.py`).
- **Everything else** (strategy panels, futures rows) is synthetic display data from
  `scripts/make_dummy_data.py` (fixed seed). It is not Bloomberg data, not a model
  output and not a test result.

Preview locally:

```bash
python3 -m http.server 8765
```
