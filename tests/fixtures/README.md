# Test fixtures

- `http/` holds recorded public API responses for the network client tests. Each response is a pair of files named after the SHA-256 request key from `steady_lift.core.http.request_key` (method, URL, parameters and body): `<key>.meta.json` stores the method, the URL as shown in provenance and `retrieved_at` (ISO 8601 UTC); `<key>.body` stores the raw body. Record a pair by running a request once live with `HttpClient(record_fixtures=True)`. API keys and signed redirect URLs are never written.
- `snapshot/` holds the synthetic inputs of SL-A Partner Snapshot (see its README).
- `dependency/` holds the synthetic SEC EDGAR inputs of SL-B Dependency Check: `company_tickers.json`, `submissions.json` and `companyfacts.json` in the shape of the public EDGAR APIs, keyed by fictional CIKs from 9900000001, and `metadata.json` with the agency subtier, fiscal year, expected row count and the capture time used as `retrieved_at`. The award transactions and reviewer decisions it pairs with live in `data/synthetic/synthetic_dependency_*.csv`.
- `thresholds_test.yaml` holds banding rules for the core tests only. Production rules live in `config/thresholds.yaml`.
- Keep fixtures small. Use synthetic entities such as "Example Air Cargo Inc." and "Example Ocean Lines PLC". Never attach invented numbers to real company names.
