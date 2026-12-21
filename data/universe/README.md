# Seed lists

CSV files that define which entities a live run reviews. Every row has a `source_url` column that points to the public record that justifies including the entity, for example a contract award notice, and a `verified_on` date.

This public repository ships no lists of real companies. Live results stay private, and so do the lists behind them. A live run of SL-A reads `partners.csv` and, if present, `identities.csv` and `capacity.csv` from this folder. The synthetic files in `data/synthetic/` (`synthetic_partners.csv`, `synthetic_identities.csv`, `synthetic_capacity.csv`) show the columns with fictional companies.

`dependency_overrides.csv` holds reviewed issuer decisions for SL-B, each with a public evidence link and a review date. It ships empty.
