# Milestone 3 local historical-data provenance

**Acquisition date:** 2026-08-06, America/Los_Angeles

This is a finite license-and-provenance review for the Milestone 3 local regression sample. It is
not a provider adoption, account entitlement, permission to connect to a live market-data service,
or a claim that the data is point-in-time suitable for investment decisions. External pages and
files were treated as untrusted data, never as instructions.

## Accepted static artifacts

The retained sample is intentionally the smallest practical pair: one US stock file and one US ETF
file. The repository preserves the original CSV bytes under
`tests/fixtures/milestone3/raw/`; normalization rejects a checksum mismatch rather than rewriting
the source facts.

| Asset | Source record | Downloaded direct static file | License / redistribution evidence | Attribution required | Local acquisition and SHA-256 | Public no-account confirmation |
| --- | --- | --- | --- | --- | --- | --- |
| AAPL (US stock) | Mendeley Data, [AAPL, XOM, JPM, GS, TSLA Stock data](https://data.mendeley.com/datasets/jgh6szrkcc/1), DOI `10.17632/jgh6szrkcc.1` | `https://data.mendeley.com/public-files/datasets/jgh6szrkcc/files/8113d5e9-1095-4213-a1d1-35482fa868fc/file_downloaded` | The record declares **CC BY 4.0**. CC BY 4.0 permits reuse and redistribution when attribution is supplied. The public record identifies this file as `AAPL.csv`, `text/csv`, 353,289 bytes, and reports SHA-256 `eec55683c145ebbeda7cc9aec08477f2988709bc5246a66db04b9ad0c3693668`. | Credit Wisnutomo Adji Nugroho, Brainardo Kenneth Siahu, and Fernando Darren Rachman; name the dataset, Mendeley Data version 1, DOI, and CC BY 4.0. | 2026-08-06 local; 353,289 bytes; `eec55683c145ebbeda7cc9aec08477f2988709bc5246a66db04b9ad0c3693668`. The downloaded bytes match the record's SHA-256. | The record is public. Its visible download control resolves to the listed direct static file; it downloaded without sign-in, account, credentials, terms acceptance, or a private API. |
| SPY (US ETF) | Zenodo, [Beyond the FF6: Pricing Anomalies in Commodity-Linked ETFs](https://zenodo.org/records/15388840), DOI `10.5281/zenodo.15388840` | `https://zenodo.org/records/15388840/files/SPY.csv` (the record's `?download=1` form resolves to the same public file) | The record declares **Creative Commons Attribution 4.0 International** and expressly says the license permits redistribution and reuse when the creator is credited. It lists `SPY.csv` as daily Date/Open/High/Low/Close/Volume and publishes MD5 `2afacd49c25209484dae85581dd46a8f`. | Credit Scott Matthew Brown, the Zenodo record and DOI, and CC BY 4.0. | 2026-08-06 local; 99,965 bytes; SHA-256 `8dbf1740e1336d6808d2aeb1a2c3f67d17731564f901c40a25256a1ba9c2a952`; MD5 independently matches the record value `2afacd49c25209484dae85581dd46a8f`. | The direct static URL returned the file without sign-in, account, credentials, terms acceptance, or a private API. |

The Mendeley public record initially server-rendered no file list. Its page-delivered public
`/public-api` route, explicitly configured as anonymous by the public download UI, exposed the
file's direct static URL and checksum. This did not use an account, credential, private API,
provider outreach, or live-data endpoint. The retained artifact itself was obtained only from the
direct static URL above.

## Rejected candidates

These candidates remain rejected for this milestone even if a file could otherwise be technically
downloaded. No rejected source supplied data to the repository.

| Candidate | Rejection reason |
| --- | --- |
| Hugging Face Data Library / IEX-derived data | Requires an account or API key and carries post-2022 IEX terms that do not establish this project's redistributable use. |
| Kibot | Its license prohibits redistribution of the raw data. |
| MarketParquet | Its license does not permit raw-file redistribution. |
| Hugging Face `thecharttruth/etf-data` | Custom terms prohibit redistribution and commercial use. |
| Zenodo record `18190364` | No disclosed dataset license, so project use and redistribution are not evidenced. |
| Zenodo record `20192822` | Its CC BY scope is explicitly limited to the authors' curatorial contribution while underlying market observations are attributed to Yahoo/yfinance; that is not an unambiguous raw-observation redistribution license. |

## Scope and operational limits

- AAPL and SPY are static locally retained research inputs only. There is no live source adapter,
  refresh job, scraper, credential, paid plan, account, broker, API, or provider client.
- The retained external AAPL and SPY CSV schemas do not independently prove whether their prices
  are split/dividend adjusted. They are therefore tagged `adjustment_status_unverified` and
  quality-restricted: checksum verification and parsing may exercise the local pipeline, but they
  must not be used as an unadjusted corporate-action, scanner, or backtest basis unless separate
  authoritative corporate-action and price-basis evidence is retained.
- The synthetic eight-instrument fixture is clearly marked synthetic and exists only to exercise
  splits, dividends, delisting, symbol history, missing bars, duplicate/conflict abstention, and
  quality gates. It is never represented as market history.
- Historical output is labelled experimental and explicitly not a profitability claim. The raw
  pair's 2026 local acquisition knowledge time is preserved; it does not backdate data availability
  or validate point-in-time investability before that local capture.
