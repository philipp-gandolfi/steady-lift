# Export control

BLUF: Gandolfi Insight published Steady Lift 0.1.0 after a documented export control self-assessment. The assessment found no license requirement for publishing this release. This page summarizes it. It is not legal advice and not an official classification.

## What was assessed

| Item | Release 0.1.0 |
| --- | --- |
| Content | Python source code, HTML templates, configuration, synthetic demonstration data, documentation and GitHub Actions workflows |
| License | Apache License 2.0 |
| Not included | Lists of real companies, live results, customer data, credentials, binary packages and containers |
| Dependencies | Not bundled. Users install them from the Python Package Index. The software bill of materials (SBOM) lists them: [`sbom/steady-lift-0.1.0.cdx.json`](sbom/steady-lift-0.1.0.cdx.json) |
| Distribution | This public repository. GitHub Pages shows synthetic demonstrations only. |

## What the software does

- SL-A Partner Snapshot reads public filings, award data, fuel prices and the sanctions list for commercial carriers.
- SL-B Dependency Check ranks vendor groups by public contract obligations and compares them with reported revenue.
- SL-C Visibility Bridge checks local freight milestone files for completeness, timeliness, order and validity.

The software does not control systems, acquire targets, direct weapons or fire, monitor people or communications, or process classified data. It opens no network ports.

It contains no cryptography of its own. It retrieves public sources over HTTPS through the `requests` library and the TLS of the user's Python installation. It uses SHA-256 only for file checksums and cache keys.

## Switzerland

The assessment follows the order that the State Secretariat for Economic Affairs (SECO) describes for goods classification: sanctions, war material, then goods control.

| Check | Finding |
| --- | --- |
| Sanctions | No delivery to sanctioned persons or countries is intended. GitHub applies its own trade controls. |
| Federal Act on War Material | Software for civilian logistics and financial data. It is not part of any weapon, munition or combat equipment. |
| Goods Control Ordinance (GKV), Annex 3, including ML21 (software) | Not specially designed or modified for military use. No match. |
| GKV Annex 2, Category 5 Part 2 (information security) | No cryptographic function as a purpose. TLS only through standard libraries. No match. |
| GKV Annex 2, other categories | No characteristics of computers, telecommunications, navigation or sensors. No match. |
| Catch-all (Article 3 paragraph 4 GKV) | No indication of a prohibited end use. Not triggered. |

This release falls under the annexes in force on 15 December 2026. SECO published new versions of Annexes 1 to 3 on 25 November 2026, in force from 1 January 2027. The assessment will be checked against them in January 2027.

## United States

- The source code originates in Switzerland. U.S. dependencies are not bundled.
- Published source code counts as "published" under 15 CFR 734.7 and is generally not subject to the Export Administration Regulations (EAR) under 15 CFR 734.3(b)(3).
- 15 CFR 742.15(b) requires a notification only for publicly available encryption source code that implements non-standard cryptography. Steady Lift contains no encryption source code.

## When a new assessment is required

- New or changed cryptography
- Data sources with non-public data
- A customer-specific version, or an installation in a Government system
- Delivery to a specific end user
- New guidance from an authority
- The new GKV annexes in force from 1 January 2027

Customer-specific versions, private installations and support are not part of this release. A customer-specific version with changed functions or technical characteristics needs its own classification before delivery.

Self-assessment by Philipp Gandolfi, Gandolfi Insight, Pratteln, Switzerland. First assessed 5 December 2026; confirmed for release 0.1.0 on 15 December 2026.
