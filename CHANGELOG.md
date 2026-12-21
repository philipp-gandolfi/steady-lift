# Changelog

All notable changes to this project are documented here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.1.0] - 2026-12-15

First public release. The demonstration videos show the preview build db4e04f. This release differs from that build only in documentation, the software bill of materials and the export control note.

### Added

- SL-C Visibility Bridge: reads carrier and forwarder milestones as generic CSV, JSON or JSON Lines, a CargoWise-style export or DCSA Track & Trace 2.2 events; checks UTC offsets, locations against a bundled UN/LOCODE extract, ISO 6346 container and air waybill check digits and the Transportation Control Number format; measures per feed and shipment the due milestones reported, event-to-report delay, order and validity, flags overdue milestones and shipments with no update after threshold, and computes a feed quality index. Exports normalized events as JSON Lines, quality as JSON and CSV and feed findings in the shared schema; synthetic generator with an answer key and a measured one-million-event benchmark.
- SL-B Dependency Check: ranks the vendor groups funded by one agency subtier (default DLA, 97AS) by net prime contract obligations, links them to SEC issuers with a recorded match method, compares obligations with consolidated annual revenue, shows the contract pricing mix and queues cases for human review. Exports findings as JSON and CSV plus a full audit trail; offline demonstration with 14 fictional vendor groups and a measured 5,000-vendor benchmark.
- SL-A Partner Snapshot: portfolio view and one-page partner snapshots for air and sea carriers from SEC EDGAR, USAspending, EIA and OFAC data, with review flags, a comparison with the previous run, JSON and CSV exports and an offline demonstration with five synthetic partners.
- Shared data models for sources, indicators, entities and findings (schema version 1.0).
- Network client with a host allowlist, a declared User-Agent for SEC, per-source rate limits, retries with backoff, a disk cache and offline replay of recorded responses.
- Banding from `config/thresholds.yaml`, with a one-sentence reason for every band.
- Deterministic JSON, CSV and HTML output, a shared page shell and a site index.
- Command line interface with the commands `snapshot`, `dependency`, `visibility` and `site`.
- Interface and documentation wording after an independent red-team review: review bands read Within threshold, Monitor, Review or Data unavailable; labels name the measured quantity; the README states the Technology Readiness Level and the limits of each module.
- Lists of real companies (`data/universe/`) are kept out of the public repository; the synthetic files in `data/synthetic/` show their format.
- A live run stops before its first request when `SL_USER_AGENT` lacks a contact email, in SL-A as already in SL-B and in the private workflow; an unmapped USAspending row now names its agency and amount.
- SL-B asks USAspending for all monthly archives first and collects them in one pass under one deadline; the log shows every minute which months are ready. When USAspending is still building, the run says how many archives remain; USAspending keeps building them, and a later run that asks for the same months collects them.
- CSV exports stream to disk, so the SL-B audit trail of a full agency fiscal year no longer runs out of memory; the private live run writes the compact audit trail (transactions of the ranked groups, rollups for every group).
- Every transfer stops after 900 seconds (configurable per source), since a slow but steady response never trips the read timeout; SL-B logs each archive download with its size and duration.
- SL-A also reads gross interest expense from `InterestExpenseNonoperating`, which many filers use since the 2024 taxonomy. Net interest stays ineligible.
- SL-A derives total liabilities from the parent's equity plus any tagged noncontrolling interests when a filer tags neither `Liabilities` nor a consolidated equity total, so Altman Z″ is available for such filers.
- Every page with synthetic data carries a "Synthetic example" badge that stays in view while scrolling and appears in the margin of every printed page.
- The SL-C exception list sorts by priority, shipment, feed, status, exception type and hours since the last report, with mouse or keyboard.
- The README and the start page describe how to work with Gandolfi Insight: prototype project, subscription reports, installation and support, without prices.
- Where the private seed lists are present, a test checks that no listed company name or identifier appears in any public file.
- SL-A counts a funding agency that is missing from the USAspending top-tier reference as federal funding outside DoD and names it in the query note, instead of dropping the whole fiscal year.
- Continuous integration (lint, offline tests, CycloneDX SBOM), a public demo site built from synthetic data only, and a weekly live run that stays in a private repository. `steady-lift site` refuses live and customer runs unless `--include-live` marks a private bundle.
- An export control note (`EXPORT_CONTROL.md`) and a CycloneDX software bill of materials for this release (`sbom/steady-lift-0.1.0.cdx.json`).

### Changed

- HTML prose uses English day-month-year dates, consistent transport and filer labels, and an explicit USAspending data-source label.
- SL-A compares exact indicator values and bands, omits period-only and standalone flag changes, and formats comparison cells like detail values. Machine values remain unchanged.
- SL-A and SL-C method pages read their displayed assumptions and cutoffs from the threshold configuration.
- SL-B and SL-C CSV exports include the E05 disclaimer in a separate column; SL-C findings JSON includes a top-level disclaimer.
- Synthetic data documentation distinguishes 200 requested journeys from 197 exported journeys and the DCSA ocean subset.
- CI pins Ruff 0.17.6 and enforces 80% coverage across the configured scoring and mapping modules.
- SL-B accepts only exact normalized names automatically. A close name match keeps its candidate and score but goes to review, and the screening ratio stays blank until a reviewer confirms the issuer.
- The Partner Snapshot method names its universe sources by type instead of linking to the source lists.
