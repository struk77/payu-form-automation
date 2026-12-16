# PayU Form Automation

This project automates PayU phone top-ups via BLIK (`topup.py`) and submitting the Faktura VAT form (`main.py`). It retrieves user information from `config.yaml` and handles both the headless BLIK checkout and invoice request.

## Prerequisites

- Python 3.13 or higher
- [uv](https://docs.astral.sh/uv/) for managing dependencies

## Setup

1. **Clone the repository:**

   ```bash
   git clone https://github.com/struk77/payu-form-automation.git
   cd payu-form-automation
   ```

2. **Install dependencies:**

   ```bash
   uv sync
   uv run playwright install chromium
   ```

3. **Create a `config.yaml` file:**

   Copy the example config and fill in your personal information:

   ```bash
   cp config.yaml.example config.yaml
   ```

   Edit `config.yaml` with your details. See `config.yaml.example` for the expected structure:

   ```yaml
   url: https://doladowania.payu.pl/faktura
   users:
     - id: 1
       tin: XXXXXXXXXX
       invoiceFrequency: MONTHLY
       invoiceAddress_name: John Doe
       invoiceAddress_street: Example Street 123
       invoiceAddress_postalCode: 00-000
       invoiceAddress_city: Example City
       invoiceAddress_country: PL

   # Per-user settings, keyed by the same id as in `users`
   users_config:
     1:
       email: john.doe@example.com   # guest-checkout email for topup.py
       allowed_numbers:              # any other number is refused (typo protection)
         - 123456789
   ```

## Usage

### Top-up via BLIK + automatic Faktura (`topup.py`)

```bash
uv run python topup.py <phone> <amount> [user_id]
```

- `<phone>`: 9-digit Polish phone number.
- `<amount>`: Top-up amount in PLN (e.g. `10`).
- `[user_id]`: Optional user ID (default is `1`).
- `--email`: Guest checkout email (overrides `users_config[user_id].email`; prompted if neither is set).
- `--show-browser`: Run Chromium visibly instead of headless.
- `--no-faktura`: Skip submitting the Faktura VAT form after payment.

Example:

```bash
uv run python topup.py 123456789 10 1
```

### Faktura only (`main.py`)

If you already have an `order_id`:

```bash
uv run python main.py <order_id> <phone> [user_id]
```

### Example

```bash
uv run python main.py 1234567890 123456789 1
```

### Debug mode

Set `LOG_LEVEL=DEBUG` to save the raw HTML response to `response.html` for troubleshooting:

```bash
LOG_LEVEL=DEBUG uv run python main.py 1234567890 123456789
```

## License

This project is licensed under the MIT License.
