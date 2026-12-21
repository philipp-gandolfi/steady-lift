# Contributing

Thank you for taking a look.

- **Questions and problems:** open an issue with one of the forms. To measure your own records, use *Use it with your data*.
- **Changes:** open a pull request against `main`. Every change goes through a pull request, the required checks and a review by the owner.
- **Data:** only public or synthetic data. Synthetic records are marked. Never post real names, account numbers, addresses or other personal data.
- **AI assistance:** say in the pull request which model built the change and which one reviewed it. Acceptance is the same for everyone: the tests.

## Run the checks

```sh
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[test]" ruff==0.16.9 mypy==2.4.1
ruff check . && ruff format --check .
mypy
pytest -q
```

The fastest way to run the project is the **Open in GitHub Codespaces** button in the README.
