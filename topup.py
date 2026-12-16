import argparse
import os
import re
import time

from playwright.sync_api import Locator, Page, TimeoutError as PlaywrightTimeoutError, sync_playwright

from main import (
    check_phone_allowed,
    get_user,
    get_user_settings,
    load_config,
    main as submit_faktura,
    normalize_phone,
)

DEFAULT_TOPUP_URL = "https://doladowania.payu.pl/"
DEFAULT_CONFIRM_TIMEOUT_S = 180
DEBUG = os.getenv("LOG_LEVEL") == "DEBUG"


def debug(message: str) -> None:
    """Print a debug line when LOG_LEVEL=DEBUG (same switch as main.py)."""
    if DEBUG:
        print(f"[debug {time.strftime('%H:%M:%S')}] {message}")


def normalize_amount(amount: str) -> str:
    """Validate top-up amount string (integer or decimal PLN)."""
    cleaned = amount.strip().replace(",", ".")
    try:
        value = float(cleaned)
    except ValueError as exc:
        raise ValueError(f"Invalid amount: {amount!r}") from exc
    if value <= 0:
        raise ValueError(f"Amount must be positive, got: {amount!r}")
    return str(int(value)) if value.is_integer() else f"{value:.2f}"


def _prompt_email() -> str:
    while True:
        email = input("Enter email for PayU top-up confirmation: ").strip()
        if "@" in email and "." in email.split("@", 1)[1]:
            return email
        print("Please enter a valid email address.")


def _select_blik(page: Page) -> None:
    blik_radio = page.locator("input[name='paymentMethod'][value='blik']")
    # Radio input is visually hidden inside a styled tile/label.
    blik_tile = page.locator(
        "label[for='paymentMethod_blik'], "
        ".payment-method-list label:has(input[value='blik']), "
        ".payment-method-list li:has(input[value='blik']), "
        ".payment-method-list div:has(> input[value='blik'])"
    ).first
    if blik_tile.is_visible():
        blik_tile.click()
    else:
        blik_radio.locator("xpath=..").click()
    if not blik_radio.is_checked():
        raise RuntimeError("Failed to select BLIK payment method.")


def start_topup_to_summary(
    page: Page,
    topup_url: str,
    phone: str,
    amount: str,
    email: str | None,
) -> str:
    """Fill Steps 1-2 on doladowania.payu.pl with BLIK and return the created order_id."""
    page.goto(topup_url, wait_until="networkidle")

    page.locator("#phone").fill(phone)
    page.locator("#checkPhone").click()

    page.locator(".step2").wait_for(state="visible", timeout=15000)
    page.locator("input[name='paymentMethod'][value='blik']").wait_for(
        state="attached", timeout=15000
    )

    amount_select = page.locator("select[name='amount']")
    amount_input = page.locator("input[name='amount']")
    if amount_select.is_visible():
        amount_select.select_option(amount)
    else:
        amount_input.fill(amount)

    email_input = page.locator("form.phone-topup-form input[name='email']")
    if email_input.is_visible():
        resolved_email = email or _prompt_email()
        email_input.fill(resolved_email)

    _select_blik(page)

    with page.expect_navigation(timeout=20000):
        page.locator("#topupSubmit").click()

    match = re.search(r"/summary/([A-Za-z0-9]+)", page.url)
    if not match:
        raise RuntimeError(f"Expected /summary/<order_id> URL, landed on: {page.url}")
    return match.group(1)


def open_blik_checkout(page: Page) -> Locator:
    """Submit the summary page and wait for the 6-digit BLIK input on eblik.pl."""
    pay_btn = page.locator(
        "form.summary-payment-form button[type='submit'], "
        "form.summary-payment-form input[type='submit']"
    )
    pay_btn.wait_for(state="visible", timeout=15000)
    pay_btn.click()

    page.wait_for_url(
        re.compile(r"eblik\.pl|e\.blik\.com|secure\.payu\.com"), timeout=30000
    )
    if "secure.payu.com" in page.url:
        page.wait_for_url(re.compile(r"eblik\.pl|e\.blik\.com"), timeout=30000)
    page.wait_for_load_state("networkidle", timeout=30000)

    blik_input = page.locator(
        "input[type='text'], input[type='tel'], input[inputmode='numeric'], "
        "input[name*='blik' i], input[id*='blik' i]"
    ).first
    blik_input.wait_for(state="visible", timeout=20000)
    return blik_input


def prompt_blik_code() -> str | None:
    """Prompt the user for a 6-digit BLIK code, or return None to cancel."""
    while True:
        try:
            raw = input("Enter 6-digit BLIK code (or 'q' to cancel): ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return None
        if raw.lower() in {"q", "quit", "cancel", "c"}:
            return None
        digits = re.sub(r"\s+", "", raw)
        if re.fullmatch(r"\d{6}", digits):
            return digits
        print("Invalid code. Please enter exactly 6 digits or 'q' to cancel.")


def cancel_blik_payment(page: Page) -> None:
    """Click the cancel button on eblik.pl if visible."""
    cancel_btn = (
        page.locator("button, a")
        .filter(has_text=re.compile(r"Anuluj|Скасувати|Cancel", re.I))
        .first
    )
    try:
        if cancel_btn.is_visible():
            cancel_btn.click()
            page.wait_for_timeout(1500)
    except PlaywrightTimeoutError:
        pass


def submit_blik_and_wait(
    page: Page,
    blik_input: Locator,
    code: str,
    timeout_s: int = DEFAULT_CONFIRM_TIMEOUT_S,
) -> tuple[bool, str]:
    """Submit the 6-digit BLIK code and wait for banking app confirmation."""
    blik_input.fill(code)
    submit_btn = (
        page.locator("button, input[type='submit']")
        .filter(has_text=re.compile(r"Dalej|Zapłać|Wyślij|Potwierdź|Далі|Next", re.I))
        .first
    )
    submit_btn.click()
    print("[BLIK] Code submitted. Confirm the payment in your banking app...")

    start = time.monotonic()
    deadline = start + timeout_s
    last_report = start
    last_url = None
    last_body = None
    while time.monotonic() < deadline:
        url = page.url
        if url != last_url:
            debug(f"BLIK wait: URL is now {url}")
            last_url = url
        if "doladowania.payu.pl/ok" in url:
            return True, url
        if "doladowania.payu.pl" in url and "/summary/" not in url:
            return False, f"Redirected to non-success page: {url}"

        if "doladowania.payu.pl" not in url:
            # Still on eblik.pl / secure.payu.com: look for a rejection message
            # and for a "return to shop" button so we don't wait for the auto-redirect.
            body = _safe_body_text(page)
            if body != last_body:
                debug(f"BLIK wait: page text changed:\n{body[:500]}")
                last_body = body
            if BLIK_ERROR_RE.search(body):
                return False, f"BLIK rejected the payment: {_first_line_matching(body, BLIK_ERROR_RE)}"
            _click_return_button(page)

        now = time.monotonic()
        if now - last_report >= 15:
            print(f"[BLIK] Still waiting for confirmation... {int(now - start)}s / {timeout_s}s")
            last_report = now
        time.sleep(0.5)

    return False, f"Timed out after {timeout_s}s waiting for payment confirmation (last URL: {page.url})"


BLIK_ERROR_RE = re.compile(
    r"nieprawidłow|niepoprawn|błędn|odrzucon|odrzuc|wygasł|anulowan|"
    r"nie powiodł|nieudan|invalid|rejected|declined|expired|failed",
    re.I,
)
RETURN_BUTTON_RE = re.compile(r"Wróć|Powrót|Kontynuuj|Zakończ|Return|Back to", re.I)
STATUS_OK_RE = re.compile(r"zrealizowan|opłacon|zakończon|sukces|completed|success|paid", re.I)
STATUS_PENDING_RE = re.compile(
    r"oczekuj|w trakcie|przetwarz|trwa|nie\s*opłacon|nieopłacon|pending|processing|waiting",
    re.I,
)
STATUS_VALUE_RE = re.compile(r"Status zamówienia:\s*(.+?)\s*(?:W czym jeszcze|$)", re.S)
STATUS_POLL_TIMEOUT_S = 120
STATUS_POLL_INTERVAL_S = 10
STATUS_FAIL_RE = re.compile(
    r"nieudan|anulowan|odrzucon|błąd|nie powiodł|wygasł|failed|cancel|rejected", re.I
)


def _safe_body_text(page: Page) -> str:
    try:
        return page.inner_text("body", timeout=1000)
    except PlaywrightTimeoutError:
        return ""
    except Exception:  # page is navigating
        return ""


def _first_line_matching(text: str, pattern: re.Pattern) -> str:
    for line in text.splitlines():
        if pattern.search(line):
            return line.strip()
    return "(no message)"


def _click_return_button(page: Page) -> None:
    """Click a 'return to shop' style button if the payment page shows one."""
    try:
        btn = page.locator("button, a").filter(has_text=RETURN_BUTTON_RE).first
        if btn.is_visible():
            print("[BLIK] Clicking return button to skip the redirect wait...")
            btn.click()
            page.wait_for_timeout(500)
    except Exception:
        pass


def check_order_status(page: Page, order_id: str) -> tuple[str, str]:
    """Look up the order on /status-transakcji.

    Returns (verdict, text) where verdict is 'ok', 'failed' or 'unknown'.
    """
    page.goto(f"{DEFAULT_TOPUP_URL}status-transakcji", wait_until="networkidle")
    page.locator("input[type='text'], input[type='tel'], input[type='number']").first.fill(order_id)
    page.locator("button, input[type='submit']").filter(
        has_text=re.compile(r"Sprawdź status", re.I)
    ).first.click()
    page.wait_for_load_state("networkidle", timeout=15000)

    text = _safe_body_text(page)
    debug(f"status page URL: {page.url}")
    debug(f"status page raw text:\n{text}")
    # Match only the value after "Status zamówienia:". The rest of the page
    # (menu, footer "W czym jeszcze moglibyśmy pomóc?") must never be classified.
    found = STATUS_VALUE_RE.search(text)
    if not found:
        debug("status verdict=unknown (no 'Status zamówienia:' block on the page)")
        return "unknown", text.strip()
    result = found.group(1).strip()
    debug(f"status value: {result!r}")
    # Order matters: "nie opłacone" must not be read as "opłacone".
    for verdict, pattern in (
        ("failed", STATUS_FAIL_RE),
        ("pending", STATUS_PENDING_RE),
        ("ok", STATUS_OK_RE),
    ):
        match = pattern.search(result)
        if match:
            debug(f"status verdict={verdict} (matched {match.group(0)!r})")
            return verdict, result.strip()
    debug("status verdict=unknown (no pattern matched)")
    return "unknown", result.strip()


def wait_for_paid_status(
    page: Page,
    order_id: str,
    timeout_s: int = STATUS_POLL_TIMEOUT_S,
    interval_s: int = STATUS_POLL_INTERVAL_S,
) -> tuple[str, str]:
    """Poll the order status until it is final (ok/failed) or the timeout passes.

    The transaction can take a while to settle, so 'pending' is retried.
    Returns the last (verdict, text); verdict stays 'pending' on timeout.
    """
    deadline = time.monotonic() + timeout_s
    attempt = 0
    while True:
        attempt += 1
        verdict, text = check_order_status(page, order_id)
        shown = " ".join(text.split())[:80]
        print(f"[4/5] Status check #{attempt}: {verdict.upper()} - {shown}")
        if verdict in {"ok", "failed", "unknown"}:
            return verdict, text
        if time.monotonic() + interval_s > deadline:
            return verdict, text
        time.sleep(interval_s)


def run_topup(
    config: dict,
    phone: str,
    amount: str,
    user_id: int,
    email: str | None = None,
    headless: bool = True,
    request_invoice: bool = True,
) -> str:
    """Run phone top-up with BLIK in headless Chromium and optionally request a faktura."""
    if request_invoice and not get_user(config, user_id):
        return f"User with ID {user_id} not found!"

    normalized_phone = normalize_phone(phone)
    phone_error = check_phone_allowed(config, user_id, normalized_phone)
    if phone_error:
        return phone_error

    normalized_amount = normalize_amount(amount)
    topup_url = config.get("topup_url", DEFAULT_TOPUP_URL)
    # Priority: --email, then users_config[user_id].email, then legacy top-level email.
    resolved_email = (
        email or get_user_settings(config, user_id).get("email") or config.get("email")
    )

    with sync_playwright() as p:
        try:
            browser = p.chromium.launch(headless=headless)
        except Exception as exc:
            return (
                f"Failed to launch Playwright Chromium ({exc}). "
                "If not installed yet, run: uv run playwright install chromium"
            )

        context = browser.new_context(locale="pl-PL")
        page = context.new_page()

        try:
            print(f"[1/5] Starting {normalized_amount} PLN BLIK top-up for {normalized_phone}...")
            order_id = start_topup_to_summary(
                page, topup_url, normalized_phone, normalized_amount, resolved_email
            )
            print(f"[1/5] Order created: {order_id}")

            print("[2/5] Opening BLIK checkout...")
            blik_input = open_blik_checkout(page)
            print(f"[2/5] BLIK checkout ready at {page.url}")

            code = prompt_blik_code()
            if code is None:
                cancel_blik_payment(page)
                return f"Payment cancelled before entering BLIK code (order {order_id})."

            print("[3/5] Waiting for BLIK confirmation...")
            confirmed, info = submit_blik_and_wait(page, blik_input, code)
            if not confirmed:
                return f"[3/5] FAILED - payment not confirmed for order {order_id}: {info}"
            print(f"[3/5] BLIK OK - redirected to {info}")

            print(f"[4/5] Checking order status for {order_id}...")
            verdict, status_text = wait_for_paid_status(page, order_id)
            print(f"[4/5] Status page says:\n{status_text}")
            if verdict == "failed":
                return f"[4/5] FAILED - order {order_id} is not paid. Faktura not requested."
            if verdict in {"unknown", "pending"} and request_invoice:
                reason = "still pending" if verdict == "pending" else "could not be classified"
                answer = input(f"[4/5] Status {reason}. Request faktura anyway? [y/N]: ")
                if answer.strip().lower() != "y":
                    return f"Stopped before faktura (order {order_id}, status unclear)."
            print(f"[4/5] Status {verdict.upper()}")
        finally:
            browser.close()

    if not request_invoice:
        return f"Top-up completed (order {order_id}). Skipped faktura request."

    print(f"[5/5] Requesting faktura for order {order_id}...")
    faktura_result = submit_faktura(config, order_id, normalized_phone, user_id)
    return f"[5/5] Order {order_id} | Faktura: {faktura_result}"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Automated PayU phone top-up via BLIK + Faktura VAT request"
    )
    parser.add_argument("phone", help="9-digit Polish phone number")
    parser.add_argument("amount", help="Top-up amount in PLN (e.g. 10)")
    parser.add_argument(
        "user_id",
        type=int,
        nargs="?",
        default=1,
        help="User ID from config.yaml (default is 1)",
    )
    parser.add_argument(
        "--email",
        help="Email address for guest checkout (overrides config.yaml 'email')",
    )
    parser.add_argument(
        "--show-browser",
        action="store_true",
        help="Run Chromium visibly instead of headless",
    )
    parser.add_argument(
        "--no-faktura",
        action="store_true",
        help="Skip submitting the Faktura VAT form after payment",
    )
    args = parser.parse_args()

    config = load_config("config.yaml")
    try:
        result = run_topup(
            config=config,
            phone=args.phone,
            amount=args.amount,
            user_id=args.user_id,
            email=args.email,
            headless=not args.show_browser,
            request_invoice=not args.no_faktura,
        )
    except ValueError as exc:
        result = str(exc)
    print(result)
