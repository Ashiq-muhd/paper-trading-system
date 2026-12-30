# Contributing

Bug reports, fixes, tests and documentation improvements are all welcome.
For a larger change, please open an issue first so we can agree on the approach.

## Setup

```bash
python -m venv .venv
source .venv/bin/activate    # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
```

## Before opening a pull request

```bash
ruff check .
pytest
```

- Add a test for any change in behaviour.
- Changes to fills, fees or P&L must keep `test_books_balance_over_a_long_random_run` passing:
  ending cash has to equal starting cash plus realized P&L.
- Keep the project simulation-only. Pull requests that place real orders will not be accepted.

## Reporting a bug

Include your Python version, the command you ran, what you expected and what happened.
