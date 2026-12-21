# Snapshot fixtures

All observations and companies in this directory are synthetic. The CIKs, award-recipient IDs,
accessions, and sample price series are test identifiers and values. The CSVs in
`data/synthetic/` hold the corresponding partner and capacity tables.

- `metadata.json` fixes the reproducible UTC clock for this demonstration.
- `companyfacts_*.json` reproduce consolidated SEC facts, including US GAAP, IFRS, fiscal
  comparatives, interim year-to-date contexts, and missing concepts.
- `submissions_*.json` and `CIK*-submissions-*.json` reproduce recent and archived SEC indexes.
- `recipient_*.json`, `funding_*.json`, and `toptier_agencies.json` reproduce USAspending
  directory and grouped transaction responses.
- `eia_*.xls` reproduce the EIA daily download, including the provider's workbook metadata rows.
- `ofac_sdn.csv` includes one fictional company, a fictitious person, and a fictitious vessel.
  The parser keeps only entity-name keys.
- `previous_findings.json` is a previous versioned report with synthetic observations as of
  2026-12-01. The current fixture run uses the same upstream shapes and a later clock.
