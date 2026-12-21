# Dependency Check methodology

Steady Lift v0.1.0 · Source review December 4, 2026

## Population and reconciliation

Select the funding subtier using the Treasury's agency-code crosswalk. It lists `97AS` as **Defense Logistics Agency**, under Department of Defense (`097`). Use the `funding` agency dimension, prime contract types `A`–`D` and `action_date`. Federal FY2025 covers October 1, 2024 through September 30, 2025, inclusive. The downloader submits separate calendar-month slices to the Custom Award Data Download and checks the returned subtier, dates, schema and available row counts. Data may be incomplete because of source timing, redactions and reporting limits. Assistance, IDV vehicles themselves, subawards, which agency administers the award, and cash outlays are outside the measure. [Agency code crosswalk](https://files.usaspending.gov/reference_data/agency_codes.csv) · [Custom Award Download API](https://github.com/fedspendingtransparency/usaspending-api/blob/master/usaspending_api/api_contracts/contracts/v2/bulk_download/awards.md) · [Treasury data guide](https://www.usaspending.gov/data/data-sources-download.pdf).

Per action, the group key is reported ultimate `recipient_parent_uei`, then `recipient_uei`. When neither is available, a literal case-folded recipient name acts as a provisional key and the case remains unmapped without confirmed evidence. Reported parent names take precedence over direct recipient names. Conflicting reported parent assignments for one recipient are flagged and suppress the proxy. The application excludes rows marked as individuals or sole proprietors and rows with no named recipient. The audit records aggregate excluded counts and amounts. Each transaction key must be unique across the acquisition. The ranking orders all eligible groups by signed obligations, with group key as a deterministic tie-breaker, before taking the requested top N. An award can have multiple legitimate actions. [Treasury column mappings for contract transactions](https://github.com/fedspendingtransparency/usaspending-api/blob/master/usaspending_api/download/v2/download_column_historical_lookups.py).

## Entity resolution and annual revenue

EDGAR's ticker index identifies issuers by CIK. It omits UEIs and some filers, including some companies without a ticker. The application tokenizes names, folds case and accents, strips trailing legal forms and indexes words and character trigrams. It compares plausible candidates with an order-sensitive matching-block similarity on a 0–1 scale. Exact normalized names receive 1.00. Candidates must score at least 0.90 and lead the next distinct CIK by at least 0.08. Only an exact normalized name is accepted automatically. A close match keeps its candidate, score and runner-up, but the group goes to review and the ratio stays blank until a reviewer records the issuer in `dependency_overrides.csv`. An indexed similarity below 0.40 is recorded as no plausible candidate. A zero score represents no accepted candidate for a private, unverified or unmatched group. Scores describe string similarity and do not carry a probability interpretation. To bound per-query cost, common features with more than 200 indexed names are omitted from fuzzy candidate generation. Exact names remain searchable. These mapping choices are prototype assumptions. [SEC documentation on ticker associations and filer identity](https://www.sec.gov/about/webmaster-frequently-asked-questions).

Reviewers can supply parent or recipient UEI, CIK, disposition, public evidence URL, rationale and review date (`reviewed_on`, YYYY-MM-DD) in `data/universe/dependency_overrides.csv`. A live run refuses an override without a review date, and the review date becomes the timestamp of that evidence. Use `issuer` for a reviewed CIK assignment and `private` for an explicitly evidenced private company. Confirm that the CIK's consolidated group contains the award recipients. The module records method, candidate, runner-up, score and evidence. An accepted automatic match must agree with EDGAR submissions. If two ranked groups map to the same CIK, the module sets the proxy aside until a reviewer reconciles their scope.

The numerator uses the selected federal fiscal-year window. The denominator uses the issuer's best-aligned consolidated annual filing period. Companyfacts aggregates standard-taxonomy facts applicable to the filing entity. We consider 10-K, 20-F and 40-F annual filings and their amendments. A period must span 350–380 days, overlap the federal fiscal year by at least 183 days and have been filed by the capture date. Maximize inclusive overlap, then prefer a period end closest to the federal window end. Within the chosen period, order eligible USD facts by filing date, then configured tag priority. In U.S. GAAP the order is `Revenues`, `RevenueFromContractWithCustomerExcludingAssessedTax` and `SalesRevenueNet`. In IFRS use `Revenue`. Annual USD facts must be positive. Non-USD facts, interim periods, issuer-specific extensions and unavailable public revenue remain visible as evidence gaps. No FX conversion is applied. Form, tag, dates, currency, accession, candidate outcome and retrieval time are exported. [SEC EDGAR APIs](https://www.sec.gov/search-filings/edgar-application-programming-interfaces).

## Concentration and pricing measures

```text
net agency obligations = sum(federal_action_obligation for all scoped group actions)
dependency_ratio       = net agency obligations / eligible annual consolidated USD revenue
positive pricing base  = sum(max(federal_action_obligation, 0) for all scoped group actions)
pricing share          = sum(positive obligations in pricing bucket) / positive pricing base
```

Obligations are federal commitments. GAAP or IFRS revenue reflects recognition by the company. Fiscal periods can differ, deobligations may reverse earlier years and unrecognized commitments can make the ratio exceed 100%. Percentages above 100% remain visible and prompt review. Negative net obligations and a missing comparable denominator leave the ratio unavailable. Exact monetary totals are retained in the audit. [USAspending data guide](https://www.usaspending.gov/data/data-sources-download.pdf) · [SEC EDGAR APIs](https://www.sec.gov/search-filings/edgar-application-programming-interfaces).

The pricing mix reads FPDS `type_of_contract_pricing` and its code from the transaction download. Fixed-price and cost-reimbursement labels determine their respective buckets. Codes are the fallback when a label is unavailable or unrecognized. Time-and-materials, labor-hour and other recognized pricing go to other. Unclassified actions are included in other-or-unknown and shown separately. The mix denominator includes positive actions, including unknowns, and excludes deobligations so valid shares stay between zero and one. Cost reimbursement carries a different cost and surveillance profile. FAR 16.301-1 describes reimbursement of allowable incurred costs. FAR 16.202-1 describes the contractor's cost exposure under firm fixed price. [FAR 16.301-1](https://www.acquisition.gov/far/16.301-1) · [FAR 16.202-1](https://www.acquisition.gov/far/16.202-1) · [DLA contract-pricing code reference, app. 1.8](https://www.dla.mil/Portals/104/Documents/DLMS/manuals/milscap/40002505m.pdf#page=87).

| Indicator | Review rule | Basis |
| --- | --- | --- |
| Dependency ratio | Monitor from 10%; Review from 50% (high concentration) | Assumption for triage |
| Cost-reimbursement share | Monitor from 50% | Assumption for triage, with risk rationale from FAR 16.3 |
| Identity and evidence | Uncertain ownership, issuer or denominator goes to a reviewer | Assumption for preserving audit evidence |

`config/thresholds.yaml` controls bands and thresholds. The page labels bands Within threshold, Monitor, Review and Data unavailable, the same words every Steady Lift module uses; the exports keep the codes green, amber, red and n/a. Pricing and concentration flags direct auditor attention. Group scope, contract terms, filing periods and evidentiary gaps remain visible. 

## SFFAS 47 and reviewer workflow

SFFAS 47 paragraphs 80–83 address highly significant relationships and the ability to participate in another party's policy decisions. Relevant evidence can include board representation, policymaking participation, management interchange, reliance on technical information, minority ownership, statutory rights and agreements. Paragraphs 83 and 86(b) place economic dependence and significant contractor volume in context. Other evidence of significant influence is required to move the relationship assessment forward. Paragraphs 87–89 describe judgment and information about significant relationships. The reviewing reporting entity decides whether disclosure is warranted, considering the relationship, ownership as appropriate and the effect on financial reporting. [FASAB SFFAS 47, paragraphs 80–89](https://files.fasab.gov/pdffiles/handbook_sffas_47.pdf#page=31).

1. Reconcile both group boundaries, the fiscal period and signed Treasury amounts.
2. Check the issuer decision, filings, pricing classification and any weak or missing fields.
3. Gather evidence of policy influence and document the reporting entity's significance and disclosure decision.

The queue shows **Needs human review** for concentration, incomplete or uncertain evidence, and specified pricing issues. **Potential – review** identifies an economic signal for a SFFAS 47 review. The queue does not assign accounting conclusions or credit ratings.

## Audit export and scaling

`findings.json` contains the schema version, source-backed indicators, mapping detail and review queue. `findings.csv` contains one row per indicator. `audit_trail.csv` contains run settings, thresholds, batch locators, every group rollup, in-scope transaction inputs, assessed issuer candidates, annual revenue candidates and indicator inputs. A full export is the default. With `--compact-audit`, the transaction-level section covers ranked groups and the rollup section still covers all groups. Every amount, date and disposition can be traced by source address, retrieval timestamp, record key or accession as appropriate. Provider download URLs may expire. Preserve original input archives and their capture times with the review record when retention is required.

The downloader batches Treasury transactions by month, requests the selected columns and caches successful responses on disk. Ranking and audit output stream the zipped CSVs. Duplicate transaction keys are checked in a temporary SQLite index. The SEC index is loaded once, issuer responses are cached, and the two EDGAR domains share a five-request-per-second limit. The offline benchmark measures local acquisition-shape processing, mapping, scoring and exporting for 5,000 fictional vendors. Live network latency, provider completeness, government deployment and reviewer accuracy remain separate measurements.

Independent prototype by Gandolfi Insight. Not affiliated with or endorsed by USTRANSCOM, DLA, CDAO or the U.S. Department of War.
