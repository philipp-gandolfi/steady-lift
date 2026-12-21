# Partner Snapshot methodology

Independent prototype by Gandolfi Insight. Not affiliated with or endorsed by USTRANSCOM, DLA, CDAO or the U.S. Department of War.

## Purpose

Partner Snapshot puts public financial and commercial operating observations for air and sea
carriers into a dated page. Analysts can trace a figure to the issuer, provider, period, and
filing or query. A review flag marks evidence for a reviewer. The prototype provides neither
a credit rating nor investment advice.

## Operator identity and source access

The public universe follows the legal names in published contract awards. CRAF and USC-10
labels describe the award vehicle. A contract award establishes the procurement relationship.
Current assignments, availability, and individual shipments are outside these data. Issuer
metrics follow the same legal entity as the snapshot. The parent name and headquarters country
are shown as context when supported by a published source. The program does not substitute
parent statements for a privately held or non-reporting operating company. Those companies have
coverage from federal prime awards, exact-name SDN review, and sourced parent metadata where
available.

The configured endpoint list and source notes are in `config/sources.yaml`. SEC requests require
a declared `SL_USER_AGENT`. The client allows at most five SEC requests per second, retries
temporary failures with backoff, and makes no requests in offline mode. The default EIA path
uses the official daily XLS downloads with no API key. EIA API v2 is an optional future adapter.
The offline inputs, prior run, and fixed timestamps are supplied with the package.

| Input | What it supports | Documentation checked 2026-12-04 |
| --- | --- | --- |
| SEC EDGAR submissions and companyfacts | Entity-level, standard-tagged US GAAP and IFRS facts, filing accessions, and Form 8-K items | [EDGAR APIs](https://www.sec.gov/search-filings/edgar-application-programming-interfaces), [SEC data access and ticker associations](https://www.sec.gov/search-filings/edgar-search-assistance/accessing-edgar-data), [Form 8-K](https://www.sec.gov/files/form8-k.pdf) |
| USAspending API v2 | Prime recipient lookup and net transaction obligations by funding agency | [Recipient directory contract](https://github.com/fedspendingtransparency/usaspending-api/blob/master/usaspending_api/api_contracts/contracts/v2/recipient.md), [funding endpoint contract](https://raw.githubusercontent.com/fedspendingtransparency/usaspending-api/master/usaspending_api/api_contracts/contracts/v2/search/spending_by_category/funding_agency.md), [top-tier code reference](https://api.usaspending.gov/api/v2/references/toptier_agencies/) |
| EIA daily prices | U.S. Gulf Coast jet fuel and Europe Brent benchmarks | [Jet fuel](https://www.eia.gov/dnav/pet/hist/EER_EPJK_PF4_RGC_DPGD.htm), [Brent](https://www.eia.gov/dnav/pet/hist/rbrteD.htm), [EIA API documentation](https://www.eia.gov/opendata/documentation.php) |
| Treasury OFAC Sanctions List Service | Primary entity names in the SDN CSV | [Sanctions List Service](https://ofac.treasury.gov/sanctions-list-service), [OFAC download notice](https://ofac.treasury.gov/sdn-list-data-formats-data-schemas/ofac-technical-actions-in-reverse-chronological-order/20240516_44) |
| Public contract notices and issuer reports | Operator names, parent companies and periodic commercial capacity | Public award notices and contract-holder lists. Each row of a private seed list records its own `source_url`; see [data/universe/README.md](../data/universe/README.md) |

## A. Financial health

The model uses up to three complete issuer fiscal years plus the comparison year whenever
available. It accepts a 350–380 day annual period. Annual anchors come from 10-K, 20-F, or 40-F
disclosures, with amendments and the latest filed comparable facts for the same exact context.
The as-of date excludes facts filed later. Monetary inputs to any ratio share one reporting
currency. Values with missing or unusable denominators appear as unavailable.

Trailing twelve months (TTM) uses the latest full year + current fiscal year-to-date − the
matching prior-year fiscal year-to-date, within seven days of the same elapsed duration. It
uses quarter-end values for balance-sheet points. The dashboard shows a valid TTM result where
available and the latest annual observation otherwise. Each metric shows its actual period.
The detailed table retains each reported annual entry. The current year-over-year growth uses
the latest annual pair. The annual margin trend requires three successive same-currency years.

| Indicator | Formula and units | Screening bands |
| --- | --- | --- |
| Current ratio | Current assets / current liabilities | Red < 1.0, green ≥ 1.5, otherwise amber |
| Cash expense coverage | Cash and cash equivalents / (annual or trailing operating expense ÷ 4) | Red < 0.5 quarters, green ≥ 1.0, otherwise amber |
| Net debt / EBITDA | (Interest-bearing debt − cash and equivalents) / (operating income + D&A). EBITDA must be positive. Net cash can produce a negative ratio. | Red > 4.0, green ≤ 2.5, otherwise amber |
| Interest coverage | Operating income / gross interest expense. Operating income serves as the EBIT proxy. | Red < 1.5, green ≥ 3.0, otherwise amber |
| Operating margin | 100 × operating income / revenue | Red < 0%, green ≥ 5%, otherwise amber |
| Three-year margin change | Latest annual margin minus the oldest of the three, in percentage points | Red < −4 pp, green ≥ 0 pp, otherwise amber |
| Revenue growth | 100 × (revenue − prior annual revenue) / prior annual revenue | Red < −10%, green ≥ 0%, otherwise amber |
| Altman Z″ | 6.56 × X1 + 3.26 × X2 + 6.72 × X3 + 1.05 × X4. X1 = (current assets − current liabilities) / total assets. X2 = retained earnings / total assets. X3 = operating income / total assets. X4 = book equity / total liabilities. | Red < 1.10, green > 2.60, amber from 1.10 through 2.60 inclusive |
| Late filing notices | Distinct NT 10-K or NT 10-Q accessions filed in the last 24 calendar months | Red ≥ 2, amber = 1, otherwise green |
| Non-reliance or bankruptcy / receivership filings | Distinct Form 8-K Item 4.02 and 1.03 accessions, counted separately | Red ≥ 1 for either indicator, otherwise green |
| Triggering-event filings | Distinct Form 8-K Item 2.04 accessions | Amber ≥ 1, otherwise green |

Thresholds are review assumptions unless the configuration cites a publication. Edward Altman’s NYU paper gives the equation on p. 22. The author’s 2017 slide 28
gives 4.35 and 5.85 for the equation with a +3.25 constant. Removing that constant from both
boundaries gives 1.10 and 2.60 for the equation used here. This prototype places both exact
cutoffs in amber, as the comparison study does. The v1 thresholds
have no carrier-sector calibration. [Altman working paper](https://web-docs.stern.nyu.edu/salomon/docs/creditdebtmarkets/S-CDM-02-06.pdf#page=22), [Altman’s zone boundaries](https://www.stoxx.com/documents/stoxxnet/Documents/Others/marketing/2_Evolution%20of%20Edward%20Altman%20Z-Score.stoxx.pdf#page=28), [model comparison](https://repec.ef.jcu.cz/pdfs/aub/2014/02/03.pdf#page=3)

### Concept selection and fallback

- Revenue uses `RevenueFromContractWithCustomerExcludingAssessedTax`, `Revenues`,
  `SalesRevenueNet`, or IFRS `Revenue`. Operating income uses `OperatingIncomeLoss` or
  IFRS operating profit. The expense base uses reported operating expenses where available,
  otherwise revenue minus operating income.
- Debt uses a combined debt/finance lease or IFRS borrowings tag where available. The fallback
  pairs tagged current debt with noncurrent debt, with separately reported short-term
  borrowings included when the chosen aggregate excludes them. Operating leases and off-balance
  commitments remain outside the v1 estimate.
- D&A uses a combined depreciation and amortization tag, or the sum of separately available
  `DepreciationExpense` and amortization tags. Actual cash obligations may differ from
  average accounting operating expense. Cash expense coverage is a ratio of cash to quarterly operating expense, not a forecast.
- Interest uses `InterestExpense`, `InterestAndDebtExpense`, `InterestExpenseBorrowings`, or
  `InterestExpenseNonoperating`, which many filers use since the 2024 taxonomy. Net interest
  (`InterestIncomeExpenseNonoperatingNet`) is ineligible because interest income offsets it.
  A filer that tags only net interest therefore shows no interest coverage.
- Total liabilities use `Liabilities`. Many filers do not tag that total. The fallback is
  total assets minus total equity. Total equity is the tagged consolidated total, including
  noncontrolling interests. Without that total, the parent's equity plus any tagged
  noncontrolling interests stands in; untagged noncontrolling interests count as zero.
  Standard concept candidates and the source selected for each number appear in the code
  and output.
- The entity-level companyfacts API excludes custom issuer extensions. Segment-only facts and
  company-specific measures can therefore be absent. Some companies report financial statements
  in currencies other than USD, so the v1 USD funding and fuel shock comparisons stay blank.
- For domestic filers, the lookback includes SEC archive blocks that overlap the date window.
  Distinct accession counts can include amendments. Foreign private issuers often report on
  different forms. 6-K narrative recognition is outside the current filing rules. A zero is
  a count from the queried index.

## B. Federal dependency

The public recipient search uses a separately sourced UEI when supplied. Otherwise it requires
an exact normalized legal-name match with one UEI. A child-scope recipient record takes
precedence. Where absent, the unique UEI is the provider search key. Amounts cover selected
non-loan prime obligations, including contracts and assistance, by action date. The three
most recent completed federal fiscal years end September 30. The query retrieves every grouped
page and maps returned numeric agency IDs to stable top-tier codes. The verified defense
code is `097`. An incomplete period or ambiguous recipient remains unavailable.

| Indicator | Calculation | Screening bands |
| --- | --- | --- |
| Defense-funded prime obligations | Signed net transaction obligations for top-tier funding code 097, including deobligations | Informational |
| Obligations / revenue | 100 × signed net defense obligations / issuer revenue in USD. The query repeats for the exact issuer fiscal dates. This is an exposure proxy. | Red ≥ 40%, amber ≥ 20%, otherwise green |
| Largest funding agency share | 100 × largest positive agency net / sum of positive agency nets in the period. Negative net agencies are excluded from this denominator. | Red ≥ 75%, amber ≥ 50%, otherwise green |

Obligations are legal commitments rather than booked revenue. A historical funding share
may reflect timing or deobligations. Subawards, IDV ceilings, cash outlays, and loan face
values fall outside the v1 definition. Publication and reconciliation delays can affect
recent years. Keep recipient amounts at the legal-entity scope of the award.

## C. Fuel exposure

| Indicator | Calculation and evidence | Screening bands |
| --- | --- | --- |
| Fuel / expense | 100 × disclosed fuel expense / operating expense. Air candidates include `AircraftFuelExpense`, `AircraftFuel` and fuel-and-related-tax tags. Sea candidates include bunker and vessel fuel expense tags. Both use standard fuel tags as fallback. | Red ≥ 30%, amber ≥ 15%, otherwise green |
| Fuel shock: change in operating income | −0.20 × reported fuel expense in USD. Volumes and other expenses stay constant. The case assumes no hedge offsets or cost pass-through. | Informational |
| Latest spot and prior average | Latest daily observation at or before the report date and the arithmetic mean of observations in the prior 52 weeks, excluding the observation day. At least 200 valid observations are required for the mean. | Informational |
| Spot vs. prior average | 100 × (latest spot / prior daily mean − 1). Jet fuel is USD/gal and Brent is USD/bbl. Brent is market context for seaborne fuel, with basis risk relative to bunker prices. | Red ≥ 20%, amber ≥ 10%, otherwise green |

## D. Public disclosures and screening

| Indicator | Calculation and evidence | Screening bands |
| --- | --- | --- |
| Material cybersecurity filings | Distinct 8-K Item 1.05 accessions in 24 months. The summary counts disclosures using the SEC item field. | Amber ≥ 1, otherwise green for a complete window |
| Transactions / control filings | Distinct 8-K Item 2.01 or 5.01 accessions in 24 months. A filing containing both counts once. | Amber ≥ 1, otherwise green for a complete window |
| Potential SDN List name matches, carrier and parent | Exact normalized legal-name comparison with primary SDN entity names. The test folds case, accents, and punctuation into a normalized legal name. Individual, aircraft, and vessel records do not enter the comparison. | Informational. A candidate is a name match for manual identity verification. |
| Parent headquarters country | Verified corporate metadata where present | Informational |

SDN coverage is limited to the primary CSV field. Aliases, ownership rules, other sanctions
lists, geographic restrictions, and legal conclusions are outside the match method. Form 8-K
items cover public material disclosures. A zero expresses the queried filing count and cannot
establish cybersecurity posture. Parent jurisdiction describes the address evidence and carries
no score.

## Reported commercial capacity

The prototype presents dated commercial company-level fleet counts and aggregate FEU volume
where a series is documented. Year-over-year change is shown when the most recent two
comparable annual entries are present and the baseline is positive. Capacity observations are
unbanded. FEU volume is a throughput measure. The live register supplies issuer-disclosed
commercial airline totals. The synthetic sea reports exercise vessel and volume paths.
Private and non-SEC firms retain only the public indicators described above. Reported fleet counts and throughput describe the operator and period in the source. Current lift availability needs separate confirmation with the carrier or the appropriate Government source.

For a future near-real-time commercial view, agree on aggregate definitions and permitted uses
with participating carriers. Evaluate licensed sources for delayed, aggregate benchmarking
and validate coverage and reporting intervals before introducing a newer data tier. Publish
each aggregate with its source time and availability definition. The v1 release shows periodic
commercial scale.

## Coverage

Coverage = populated numeric current indicators / all current indicators for the partner’s
mode. A numeric zero counts as observed. The mode excludes capacity measures for the other
domain. Coverage omits text metadata and explanatory flags. The report publishes the most
adverse observed band per section. Unbanded and missing values are excluded from the
section band. A band describes an indicator or section under the documented rule.

The pages label bands in plain words: Within threshold (green), Monitor (amber) and Review (red).
Data unavailable marks a missing value. Reference only marks a reported figure that has no band rule.

## Review flags and changes since the prior run

Rules are versioned in `config/thresholds.yaml`. A review flag is triggered by Altman Z″ below 1.10, at least
two red company-level indicators, an Item 1.03 filing, a new Item 1.05 accession compared with
a prior usable filing window, or cash expense coverage below 0.5 quarters. Market price deviations are
context and do not count toward the multiple-red review rule. Names, country, and OFAC
candidates do not generate a financial review flag. Rules surface evidence for review and
do not assign probabilities. The comparison reports material changes in the displayed
figures or bands, period rollovers, and review-rule transitions. The synthetic baseline uses
2026-12-01. Live comparison uses the prior same-mode JSON from the output location.

## Virtual demonstration

| Time | Screen action | What to show |
| --- | --- | --- |
| 0:00–0:30 | Open the offline portfolio | Five synthetic partners, mixed filing coverage and the report date |
| 0:30–1:00 | Switch the Air and Ocean filters and sort by Indicator coverage | The same evidence model applies in both domains |
| 1:00–1:30 | Select Flagged for review and open Example Harbor Cargo | The lower Altman Z″ zone, cash expense coverage, and visible source references |
| 1:30–2:00 | Open the detail and print view | A–D evidence, reported commercial capacity by period, and the one-page layout |
| 2:00–2:30 | Expand the filing source details | The synthetic accession and date behind a filing count |
| 2:30–3:00 | Open Example Regional Air Freight and show Changes since prior run | The new cybersecurity disclosure (Form 8-K, Item 1.05) relative to the supplied prior run |
| 3:00–3:30 | Return to the portfolio and open the downloads | The same current and historical data in JSON and CSV |
