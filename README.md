# example-project

[![tests](https://github.com/philipp-gandolfi/example-project/actions/workflows/tests.yml/badge.svg)](https://github.com/philipp-gandolfi/example-project/actions/workflows/tests.yml)

**One sentence in bold: what the project shows, for whom, on which data.**

Status: `alpha` · Python 3.11–3.13 · Model data, each record marked MODEL

## Try it in two minutes

[![Open in GitHub Codespaces](https://github.com/codespaces/badge.svg)](https://codespaces.new/philipp-gandolfi/example-project?quickstart=1)

**No install:** open a codespace, wait until the terminal is ready (about two minutes), then run `example-project`. A codespace runs on the free monthly hours of your own GitHub account.

With pip:

```sh
git clone https://github.com/philipp-gandolfi/example-project
cd example-project
python3 -m venv .venv && . .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -e .
example-project
```

## What you will see

<!-- Paste the real output of the demo command. -->

## The problem

<!-- Two or three sentences a manager understands. -->

## What it does

<!-- The rule, the check, the result. -->

## Run the checks

```sh
pip install -e ".[test]" ruff==0.16.9 mypy==2.4.1
ruff check . && ruff format --check .
mypy
pytest -q
```

The same checks and the demo command run on Python 3.11 to 3.13 in GitHub Actions ([`tests.yml`](.github/workflows/tests.yml)) and in GitLab CI ([`.gitlab-ci.yml`](.gitlab-ci.yml)), so a copy of this repository on GitLab tests itself the same way.

## Status: alpha

<!-- The honest limit: what is tested, on which data, and what has not run in a live environment. -->

## How this was built

Requirements, decision rules and acceptance criteria by Philipp Gandolfi. Implemented with AI coding assistants (Claude, ChatGPT); the model that builds a change never reviews it. Acceptance is based on the tests in this repository.

## Releases and security

Every release carries the wheel, the source archive, an SBOM and signed build provenance. Verify a download with `gh attestation verify <file> --repo philipp-gandolfi/example-project`. Report a security problem privately, see [SECURITY.md](SECURITY.md).

## License

Apache 2.0, see [LICENSE](LICENSE).

## Contact

[philipp.gandolfi@gmail.com](mailto:philipp.gandolfi@gmail.com) · [LinkedIn](https://www.linkedin.com/in/grinderxxi)
