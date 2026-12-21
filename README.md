# Steady Lift

Steady Lift gives logistics teams dated evidence for carrier reviews, vendor screening, and freight data checks. Partner Snapshot summarizes public carrier records. Dependency Check flags vendor relationships for review. Visibility Bridge checks commercial freight events in batch files.

The three modules run offline on synthetic examples. Each indicator identifies its source and shows the reporting period when available. Public demonstrations use synthetic data only. Live results for named companies stay private. The prototype code carries the Apache License 2.0.

> Independent prototype by Gandolfi Insight. Not affiliated with or endorsed by USTRANSCOM, DLA, CDAO or the U.S. Department of War.

## Status

Version 0.1.0, released 15 December 2026. All three modules run offline on the shared core: data models, network policy, review bands and output. The offline demonstrations support Technology Readiness Level 4: integrated components validated on synthetic data in a local lab. Validation on representative, approved samples comes next.

## Modules

| Module | Question it helps answer | Main outputs |
| --- | --- | --- |
| SL-A Partner Snapshot | Which public carrier observations need review? | Portfolio view, printable carrier snapshots, JSON and CSV |
| SL-B Dependency Check | Which vendor groups warrant review based on obligations, issuer evidence, and contract pricing? | Vendor groups ranked by net obligations, review queue, JSON and CSV, audit trail |
| SL-C Visibility Bridge | Which freight updates are missing, late, out of order, or invalid? | Feed quality index per file, feed exceptions with shipment timelines, normalized events, JSON and CSV |

## How it works

- Public sources only. Every host is listed in `config/sources.yaml`, and the network client refuses all others.
- Each indicator carries its value, period, review band, a one-sentence reason, and at least one source. Configured thresholds and missing evidence stay visible.
- Review bands read Within threshold, Monitor, Review, or Data unavailable in every module. They come from [`config/thresholds.yaml`](config/thresholds.yaml), where each threshold states its rationale and its source, or the word ASSUMPTION. The code holds no threshold values.
- Offline runs read recorded responses and synthetic examples only. Their output is byte-identical from run to run.
- Each module writes `index.html` for people, `findings.json` for machines, and `findings.csv` for spreadsheets.

## Quick start (offline)

```bash
python -m pip install -e ".[dev]"
pytest
steady-lift snapshot --out site/snapshot --offline
steady-lift dependency --agency-subtier 97AS --fiscal-year 2025 --top 50 --out site/dependency --offline
steady-lift visibility --input data/synthetic/synthetic_milestones.csv --out site/visibility --offline
steady-lift site --out site
```

SL-C also reads your own milestone file, as generic CSV, JSON or JSON Lines, a TMS milestone export, or selected DCSA Track & Trace 2.2 events: `steady-lift visibility --input my_feed.csv --out site/visibility`. Each run processes one file. The columns are described in [docs/visibility-mapping.md](docs/visibility-mapping.md). `steady-lift visibility --generate 200 --seed 42` rewrites the synthetic demonstration batch.

Open `site/index.html` in a browser. The pages need no server and no internet connection.

## Live run

Live runs call public APIs. Use a declared organization and contact address for SEC data access: set `SL_USER_AGENT` to an organization name and a contact email. The current build reads the EIA history workbooks and needs no API key. For Defense award data, record the reporting window and verify source coverage before you interpret it.

SL-B defaults to the latest federal fiscal year that ended at least 95 days before the run, because Defense contract actions reach public FPDS data after a 90-day delay. Set `--fiscal-year` to choose another year. Reviewed issuer decisions go in `data/universe/dependency_overrides.csv`, each with a public evidence link and the review date.

A live run of SL-A needs seed lists in `data/universe/`: `partners.csv`, and optionally `identities.csv` and `capacity.csv`. This public repository ships none. The synthetic files in `data/synthetic/` show the format; lists of real companies stay in the private repository.

## Public demo, private live results

Public Pages are built from synthetic examples. The workflow `.github/workflows/pages.yml` builds all three modules offline and publishes them to GitHub Pages, and `steady-lift site` refuses any live or customer run.

Live results name real companies, so they stay private. A separate private repository runs `.github/workflows/live.yml` every Monday and on demand; the workflow stops if its repository is public. It stores the results as a restricted workflow artifact, kept for 90 days under the workflow configuration. Set `SL_USER_AGENT` as a repository variable there, and optionally `SL_FISCAL_YEAR`. Access follows the private repository's permissions, so check who can open the artifact before you share it. `steady-lift site --include-live` labels a local bundle as private; the label does not restrict access.

## Working with Gandolfi Insight

Gandolfi Insight provides each module as a fixed-scope prototype project with an agreed delivery schedule and an acceptance review. Three options can follow, each with its own written scope:

- recurring snapshot reports by subscription, priced per reporting cycle;
- installation in the end user's environment and adaptation to its data;
- support for an installed version.

Gandolfi Insight works remotely and sells defined deliverables, not hours. Prices depend on the agreed scope and are not published here. Work in a Government environment starts with the sponsor's data boundary and authorization process. To discuss a prototype project, write to the contact address in [DISCLAIMER.md](DISCLAIMER.md).

## Limitations

- Steady Lift is a prototype. It is not a government information system and has no authority to operate (ATO).
- Public data can be incomplete, delayed, revised or matched to the wrong entity. Check the source record before acting on an output.
- Federal obligations are commitments, not revenue. Ratios built on them are screening aids.
- A sanctions list match is a lead to verify, never a determination. The absence of a match is not a clearance.
- Synthetic examples are labeled and describe no real company, shipment or contract.
- Visibility Bridge checks the format of Transportation Control Numbers only and checks locations against a bundled UN/LOCODE extract. It reads files, not live feeds.
- The benchmarks in `docs/` are local runs on synthetic data. They state input size and run conditions and promise no service level.

## Data sources and terms of use

Steady Lift uses public data and labels synthetic examples. Each published indicator identifies its source and reporting period when available. The Apache-2.0 license applies to the project code. Follow the publisher's terms and any third-party rights for the data you reuse.

| Source | Use and terms |
| --- | --- |
| [SEC EDGAR](https://www.sec.gov/search-filings/edgar-application-programming-interfaces) | Filing metadata and company facts. Set `SL_USER_AGENT` to an organization name and contact email. The SEC fair-access limit is 10 requests per second in aggregate. Steady Lift caps its SEC requests at five per second and uses caching and backoff. Preserve the filing reference and reporting period. [SEC fair-access guidance](https://www.sec.gov/search-filings/edgar-search-assistance/accessing-edgar-data) |
| [USAspending.gov](https://www.usaspending.gov/federal-spending-guide) | Federal award and transaction data. Record the query, period, retrieval date, and award or recipient identifier. Obligations represent commitments and may be adjusted. They measure a different quantity from vendor revenue or cash paid. Coverage, reporting lags, and recipient matching can affect results. [USAspending API documentation](https://api.usaspending.gov/docs/endpoints) |
| [U.S. Energy Information Administration (EIA)](https://www.eia.gov/petroleum/prices/) | The current build reads the published history workbooks for [Brent](https://www.eia.gov/dnav/pet/hist/rbrteD.htm) and [U.S. Gulf Coast jet fuel](https://www.eia.gov/dnav/pet/hist/EER_EPJK_PF4_RGC_DPGD.htm) spot prices. No API key is needed. EIA data is in the public domain; credit EIA as the source. [EIA copyrights and reuse](https://www.eia.gov/about/copyrights_reuse.php) |
| [OFAC Sanctions List Service](https://ofac.treasury.gov/sanctions-list-service) | Use the official downloadable lists and record the list name and retrieval time. The current build compares primary entity names on the SDN List; a reviewer checks aliases, ownership, and other lists separately. Treat name matches as leads. Verify identity and applicable program details in the original record. Absence of a list match provides no sanctions clearance. [OFAC search guidance](https://ofac.treasury.gov/sanctions-list-search-tool) |

## Security, corrections and export control

Report security issues privately as described in [SECURITY.md](SECURITY.md). [DISCLAIMER.md](DISCLAIMER.md) explains how to request a correction.

[EXPORT_CONTROL.md](EXPORT_CONTROL.md) summarizes the export control self-assessment for this release. The software bill of materials (SBOM) for version 0.1.0 is [`sbom/steady-lift-0.1.0.cdx.json`](sbom/steady-lift-0.1.0.cdx.json).

## License

The prototype code carries the Apache License 2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE). Separate terms apply to source material and customer-specific work; the agreement for that work sets the rights in it.

Philipp Gandolfi · Gandolfi Insight · Pratteln, Switzerland
