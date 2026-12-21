# Security policy

Independent prototype by Gandolfi Insight. Not affiliated with or endorsed by USTRANSCOM, DLA, CDAO or the U.S. Department of War.

## Supported version

The maintainer applies security fixes to the latest commit on the `main` branch. This policy sets no response time and grants no authorization for any environment.

## Report a security issue

Use the repository's private vulnerability reporting on GitHub, or email philipp.gandolfi@gmail.com with the subject “Steady Lift security report.” Include the affected version or commit, the component, the observed behavior, and the potential impact. Use a sanitized synthetic example. Ask for an approved channel before you share sensitive evidence.

Keep vulnerability details private while the report is assessed and disclosure is coordinated. Use a local copy with synthetic data for any investigation. Keep credentials, personal data, controlled information, and third-party records out of email attachments, public issues, and pull requests.

## Before deployment

Continuous integration produces a CycloneDX software bill of materials for each run. Before any deployment, review the release dependencies, access, logging, and update process with the system owner. The sponsor defines the system boundary, and the authorizing official decides on authorization.

Philipp Gandolfi · Gandolfi Insight · Pratteln, Switzerland
