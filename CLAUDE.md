# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Commands

```bash
uv sync                                              # Python >=3.13 required
uv run playwright install chromium                   # headless browser for topup.py
cp config.yaml.example config.yaml                   # then fill in personal details
uv run python topup.py <phone> <amount> [user_id]    # BLIK top-up + faktura (user_id defaults to 1)
uv run python main.py <order_id> <phone> [user_id]   # faktura only for existing order
LOG_LEVEL=DEBUG uv run python main.py ...            # also writes raw response to response.html
```

There are no tests and no linter configured.

## Architecture

- **`main.py`**: Automates the PayU "Faktura VAT" form at `config["url"]` in three HTTP steps:
  1. `GET` the form page. The CSRF flow needs two tokens from this one response: the `XSRF-TOKEN` cookie (sent back as the `X-XSRF-TOKEN` header) and the hidden `<input name="_token">` in the HTML (sent in the POST body). If either is missing the script returns an error string. This usually means PayU changed the form.
  2. `POST` a payload built from the selected `users` entry in `config.yaml`, plus `_token`, `order` and `phone`. The same `requests.Session` is used for both calls so cookies carry over.
  3. Parse the response for `div.alert-success` or `div.alert-danger` and print its text.
- **`topup.py`**: Automates the guest BLIK top-up flow in headless Playwright (`https://doladowania.payu.pl/` → `POST /phone` → `POST /topup` → `/summary/<order_id>` → `secure.payu.com` → `eblik.pl`), prompts for the 6-digit BLIK code in the terminal, waits for redirect to `/ok` after banking app confirmation, and then delegates invoice submission to `main.py` (`get_user` / `main`).

Things to know before changing it:

- Keys in a `config.yaml` user entry are sent as form fields unchanged. This includes `id`, which is also used to pick the user. The names (`invoiceAddress_name`, `tin`, ...) must match PayU's form fields exactly, so adding a field to the config adds it to the POST. Per-user settings that must NOT be posted to the faktura form (`email` for `topup.py` guest checkout, `allowed_numbers`) live in the separate `users_config` dict, keyed by the same id as `users`, never inside a `users` entry. `check_phone_allowed` (in `main.py`) fails closed: `topup.py` and `main.py` refuse any phone not in the user's `allowed_numbers`, which guards against typos. A legacy top-level `email` is still used as a fallback.
- `main()` reports every outcome, including failures, by returning a string. The script never raises or sets a non-zero exit code on a failed submission, so check the printed text.
- `config.yaml` holds personal data (TIN, address) and is gitignored. Never commit it or paste its contents anywhere. `uv.lock` is also gitignored, although a copy exists locally.
- This directory is its own git repository. The parent folder (`my-github-projects/`) is not.
