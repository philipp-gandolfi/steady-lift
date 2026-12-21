# Using this template (delete this file afterwards)

Standard 2.1 · 9 December 2026

1. **Create the repository:** on GitHub, *Use this template* → *Create a new repository*, private until the red team is done.
2. **Rename:** replace `example-project` and `example_project` everywhere (README, pyproject.toml, src folder, tests, devcontainer, workflows, `.gitlab-ci.yml`, SECURITY.md, issue config).
3. **Settings:** run `python scripts/harden_repo.py --repo NAME` in `portfolio-ops` (dry run), then again with `--apply`. It sets labels, merge settings and Dependabot security updates. GitHub Free offers some features only for public repositories; the script lists them as *after going public*.
4. **Before going public:** fill in the README sections, add topics, upload a social preview image (Settings → General), update CHANGELOG.md.
5. **Going public:** change the visibility, then run `harden_repo.py --repo NAME --apply` again. It turns on CodeQL, private vulnerability reporting, the *Protect main* ruleset with the required checks, the `release` environment with Philipp as required reviewer, and GitHub Pages if `docs/index.html` exists.
6. **First release:** set the version in pyproject.toml and CHANGELOG.md, merge, then push the tag `v0.1.0`. The release workflow builds, attests and waits for Philipp's approval.
7. **Data rule:** only synthetic or public data. Real company data stays in a private repository.
8. **Workflow:** issue → one model builds → pull request → the other model red-teams → Philipp merges → release → announcement.

## What the standard includes

| Part | File or setting |
|---|---|
| Tests on Python 3.11 to 3.13 with ruff, ruff format, mypy strict and pytest | `.github/workflows/tests.yml` |
| The same checks in GitLab CI, for a copy of the repository on GitLab | `.gitlab-ci.yml` |
| Release with SBOM, signed build provenance and an approval step | `.github/workflows/release.yml`, environment `release` |
| OpenSSF Scorecard, results in the Security tab | `.github/workflows/scorecard.yml` (public only) |
| Dependency review on pull requests | `.github/workflows/dependency-review.yml` (public only) |
| Link check, weekly and on Markdown changes | `.github/workflows/links.yml` |
| Pinned actions, kept current | commit SHAs in all workflows, `.github/dependabot.yml` |
| Review by the owner | `.github/CODEOWNERS`, ruleset *Protect main* |
| Issue forms for problems, ideas, corrections and own data | `.github/ISSUE_TEMPLATE/` |
| Pull request checklist with builder and red team | `.github/pull_request_template.md` |
| Private reporting and data rules | `SECURITY.md`, private vulnerability reporting |
| Code scanning | CodeQL default setup (public only, set by `harden_repo.py`) |
| Try it without installing | `.devcontainer/devcontainer.json` |
