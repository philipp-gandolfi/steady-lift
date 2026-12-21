# Visibility Bridge: mapping and measurement

Steady Lift v0.1.0 · Source review December 4, 2026

The Visibility Bridge reads commercial carrier and forwarder milestones, turns each row into one normalized event in UTC, and measures how complete, timely, ordered and valid each feed is. It judges a feed only by the data the feed contains. No schedule, contract or reference outside the file is needed.

## Inputs

| Format | File | Notes |
| --- | --- | --- |
| Generic CSV | `.csv` with the columns below | One row per milestone. Extra columns are ignored. |
| Generic JSON | `.json`, an array of objects with the same field names | |
| JSON Lines | `.jsonl` or `.ndjson`, one object per line | For large batches and streamed files. |
| TMS export | `.csv` with the labels in `config/visibility.yaml` | **Assumption.** A CargoWise-style milestone export. Labels differ between installations; change them in the configuration, not in code. No proprietary schema is reproduced. |
| DCSA Track & Trace 2.2 | `.json`, an array of events or `{"events": [...]}` | See the DCSA section. |

The format is detected from the extension and the header; `--format` overrides it.

| Column | Required | Meaning |
| --- | --- | --- |
| `shipment_ref` | yes | The shipment the milestone belongs to |
| `tcn` | no | Transportation Control Number, for Defense cargo |
| `mode` | yes | `sea` (or `ocean`) or `air` |
| `event_code_src` | yes | The milestone as the source names it, for example `gate_in`, `Gate In` or `Departure` |
| `event_time` | yes | When it happened or is expected, RFC 3339 with offset |
| `event_time_type` | yes | `actual`, `estimated` or `planned` |
| `location_code` | for physical events | UN/LOCODE |
| `received_at` | yes | When the report reached the feed, RFC 3339 with offset |
| `container_no` | sea | ISO 6346 container number |
| `awb_no` | air | Air waybill number, `PPP-SSSSSSSC` |
| `bl_no` | sea | Bill of lading reference |
| `carrier` | no | Carrier name |
| `source_system` | no | Feed name; defaults to `--feed` or the file name |

New sources implement `MilestoneSource.iter_events()` in `src/steady_lift/visibility/adapters.py`, which yields row number and row. A queue consumer or an API poller could implement it; the current demonstration processes one file per run, and streaming would need a separate adapter and its own validation. An `X12Mapping` interface takes a licensed ANSI X12 214 or 315 mapping. The repository holds no X12 content. The Department of Defense publishes its Transportation EDI conventions through USTRANSCOM's Defense Transportation Electronic Business committee, among them 214.A (motor carrier shipment status, version 10, December 2023) and 315.A (ocean status details, version 18, January 2023). [DTEB conventions](https://www.ustranscom.mil/cmd/associated/dteb/dod-transportation.cfm) · [214.A](https://www.ustranscom.mil/cmd/associated/dteb/files/transportationics/dteb214a004010_Version_10.pdf) · [315.A](https://www.ustranscom.mil/cmd/associated/dteb/files/transportationics/dteb315a004010_Version_18.pdf)

## Event model and crosswalk

| Event | Expected for | TMS label (assumption) | DCSA 2.2 | IATA ONE Record |
| --- | --- | --- | --- | --- |
| `booked` | sea, air | Booking Confirmed | `SHIPMENT` `CONF`, document `BKG` | LogisticsEvent on the booking |
| `gate_in` | sea | Terminal Gate In | `EQUIPMENT` `GTIN` | LogisticsEvent at the receiving facility |
| `loaded` | sea, air | Loaded | `EQUIPMENT` `LOAD` | LogisticsEvent for loading on the movement |
| `departed` | sea, air | Departure | `TRANSPORT` `DEPA` | LogisticsEvent for departure |
| `arrived` | sea, air | Arrival | `TRANSPORT` `ARRI` | LogisticsEvent for arrival |
| `discharged` | sea | Discharged | `EQUIPMENT` `DISC` | LogisticsEvent for unloading |
| `customs_released` | sea, air | Customs Release | outside 2.2 | LogisticsEvent for customs release |
| `out_for_delivery` | sea, air | Out for Delivery | outside 2.2 | LogisticsEvent for dispatch to the consignee |
| `delivered` | sea, air | Proof of Delivery | outside 2.2 | LogisticsEvent for delivery |
| `exception` | any | Exception Reported | outside 2.2 | LogisticsEvent with an exception reason |

**Assumption.** Each shipment has one transport leg, and its milestones follow the order above for its mode. The sequences live in `config/visibility.yaml`.

IATA ONE Record describes such milestones as `LogisticsEvent` objects with an event date, an event time type and a location. The table records the semantic correspondence; exchange in ONE Record format and conformance testing are outside this prototype. [IATA ONE Record cargo ontology](https://onerecord.iata.org/ns/cargo/index-en.html)

### DCSA Track & Trace 2.2

DCSA events carry `eventType`, one of `shipmentEventTypeCode`, `transportEventTypeCode` or `equipmentEventTypeCode`, `eventClassifierCode` (`ACT` actual, `EST` estimated, `PLN` planned), `eventDateTime` and `eventCreatedDateTime`. The bridge keys a shipment by its booking reference (`BKG`), then its transport document (`TRD`), then the equipment reference. It takes the location from `eventLocation` or `transportCall`, and the container from `equipmentReference`. `eventCreatedDateTime` stands in for the receipt time, so the report delay measures the time from the event to the publisher's record. Codes outside the table, such as `GTOT`, are counted as outside the event model and are neither scored nor rejected. Because Track & Trace 2.2 ends at discharge, a DCSA feed is measured against the sequence booked → gate in → loaded → departed → arrived → discharged. [DCSA Track & Trace implementation guide](https://developer.dcsa.org/implementing-track-and-trace)

## Checks

| Check | Rule | Source |
| --- | --- | --- |
| Time | RFC 3339 with a known offset; `-00:00` and missing offsets are refused. Times are converted to UTC. | RFC 3339 |
| Location | Five characters, two letters and three letters or digits 2–9, listed in `data/reference/unlocode_extract.csv`. Booking and exception events may come without a location. | [UNECE Recommendation 16](https://unlocode.unece.org/recommendation16/) |
| Container | Owner code, category U, J or Z and six digits; check digit from the positional weights 2^0 to 2^9, letters valued from A = 10 skipping multiples of 11, sum modulo 11, a remainder of 10 counting as 0. Example: `BICU 123456 5`. | [BIC check digit](https://www.bic-code.org/check-digit-calculator/) · ISO 6346 |
| Air waybill | Three-digit airline prefix and eight-digit serial; the last digit equals the first seven of the serial modulo 7. Example: `777-12345675`. | IATA cargo rules |
| TCN | 17 letters or digits; position 16 is never I or O. | [DTR Part II, Appendix L](https://www.ustranscom.mil/dtr/part-ii/dtr_part_ii_app_l.pdf) · [DLMS ADC 303](https://www.dla.mil/Portals/104/Documents/DLMS/ADC/ADC303_TransportationID_WAWF_TCN_BL.pdf) |
| Bill of lading | Up to 35 letters, digits or hyphens. Carriers define the rest. | Assumption |
| Clock | An actual milestone reported before it happened is flagged and left out of the measures. | |

Rows that cannot become events are kept with their row number and reason: missing shipment reference, unknown mode, event code or time type, unreadable time, an over-long field or a malformed record.

To refresh the location list, download a UNECE release, unpack the CSV parts and run `python -m steady_lift.visibility.locations Part1.csv Part2.csv Part3.csv --code USSAV --code DEBRV --out data/reference/unlocode_extract.csv`, or `--all` for every active location. [UN/LOCODE publications](https://unlocode.unece.org/publications/)

## Measures

All measures are computed per shipment, then pooled per feed. Each shipment is seen at a cutoff: only rows received by then count. The trend repeats the calculation at one cutoff per day for the previous three days.

**Due milestone.** A milestone is due when a later milestone of the same shipment has an actual report; without its own actual report it is missing. A milestone is also due when the event time in its latest estimate, the one received last, lies more than `eta_grace_hours` (24) in the past; without an actual report it is overdue. Milestones between the last actual report and an overdue one are not yet judged.

**No update after threshold** (flag `gone_dark`). An unfinished shipment is flagged when `gone_dark_hours` (48) have passed since the later of its last actual milestone and the expected time of its next milestone. A vessel at sea with a valid estimated arrival is therefore not flagged; one whose estimate passed two days ago without an update is. The flag is a feed finding: verify the shipment status with the feed owner.

| Measure | Formula |
| --- | --- |
| Due milestones reported | due milestones with an eligible actual report ÷ due milestones |
| Reports on time | actual reports with delay ≤ `on_time_hours` (12) ÷ actual reports; delay = received_at − event_time |
| Report delay | median and nearest-rank 90th percentile (rank ⌈0.9·n⌉) of the delay in hours |
| Milestones in order | consecutive reported milestones in time order ÷ consecutive pairs, using the earliest actual of each milestone in sequence order |
| Valid rows | rows without a failed check ÷ all rows, unreadable rows included |
| Missing references | shipments where no row carries a required reference (container and bill of lading at sea, air waybill in the air), or where a row lacks the TCN that other rows carry |
| Feed quality index | 100 × (0.40 × reported + 0.25 × on time + 0.15 × in order + 0.20 × valid); none if a component has no denominator |

Feed quality index bands: Within threshold from 90, Monitor from 75, Review below. The index describes the tested file, not shipment status or system readiness. Weights, limits and bands are prototype assumptions set in `config/thresholds.yaml`, each with its rationale.

Only actual reports received by the cutoff and not reported before they happened count as eligible. Estimates and planned times set expectations; they never count as reports.

## Outputs

| File | Content |
| --- | --- |
| `index.html` | Feed quality, trend, exceptions and timelines of the most urgent shipments |
| `method.html` | This method in short |
| `events_normalized.jsonl` | One normalized event per line, UTC, with issues and input row number |
| `quality.json` | Input file name, size and SHA-256, settings, feed and shipment measures, unreadable rows |
| `quality.csv` | One row per feed and per shipment |
| `findings.json`, `findings.csv` | Feed indicators in the shared Steady Lift schema |

## Synthetic data

`steady-lift visibility --generate 200 --seed 42` writes the same fictional journeys as generic CSV and JSON, a TMS export and DCSA events. It also writes `synthetic_replay.json` with the batch size, seed and cutoff, and `synthetic_answer_key.json` with the defects planted in each shipment and the flags they must cause. The monitor never reads the answer key; the tests compare its findings with it. All carriers, shipments, containers, air waybills and TCNs are fictional.

## Operation and limits

The bridge opens no ports and makes no network calls. It reads one local file up to the configured size, validates every field, executes nothing from the input and writes static files. CSV exports neutralize leading formula characters. Each run processes one file; a schedule can repeat it for each new file. Streaming would need a separate adapter and its own validation.

Not included: military system interfaces, multi-leg journeys, X12 parsing, ONE Record exchange, and authority to operate in a government environment. A government deployment needs the sponsor's data boundary, access control, logging and an assessment of the hosting environment.

Independent prototype by Gandolfi Insight. Not affiliated with or endorsed by USTRANSCOM, DLA, CDAO or the U.S. Department of War.
