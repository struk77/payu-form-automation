import os
import re
import yaml
import argparse

import requests
from bs4 import BeautifulSoup


def load_config(config_path):
    with open(config_path, "r") as f:
        return yaml.safe_load(f)


def get_user(config: dict, user_id: int) -> dict | None:
    """Return the user config dict matching user_id, or None if missing."""
    user = next((u for u in config.get("users", []) if u.get("id") == user_id), None)
    return user if isinstance(user, dict) else None


def get_user_settings(config: dict, user_id: int) -> dict:
    """Return the `users_config` entry for user_id (email, allowed_numbers), or {}."""
    entry = (config.get("users_config") or {}).get(user_id)
    return entry if isinstance(entry, dict) else {}


def normalize_phone(phone: str) -> str:
    """Normalize a Polish mobile number to 9 digits."""
    digits = re.sub(r"[\s-]+", "", str(phone).strip())
    if digits.startswith("+48"):
        digits = digits[3:]
    if not re.fullmatch(r"\d{9}", digits):
        raise ValueError(f"Expected a 9-digit phone number, got: {phone!r}")
    return digits


def check_phone_allowed(config: dict, user_id: int, phone: str) -> str | None:
    """Return an error message unless `phone` is in the user's allowed_numbers.

    Fails closed: a user without allowed_numbers cannot top up or request invoices.
    """
    allowed = get_user_settings(config, user_id).get("allowed_numbers") or []
    if not allowed:
        return (
            f"No allowed_numbers configured for user {user_id}. "
            "Add them under users_config in config.yaml."
        )
    normalized_allowed = {normalize_phone(n) for n in allowed}
    if normalize_phone(phone) not in normalized_allowed:
        return (
            f"Phone {normalize_phone(phone)} is not in allowed_numbers for user {user_id} "
            f"(allowed: {', '.join(sorted(normalized_allowed))}). Typo?"
        )
    return None


def main(config, order_id, phone, user_id) -> str:
    url = config["url"]
    user = get_user(config, user_id)

    if not user:
        return f"User with ID {user_id} not found!"

    try:
        error = check_phone_allowed(config, user_id, phone)
    except ValueError as exc:
        return str(exc)
    if error:
        return error

    with requests.Session() as session:

        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/114.0.0.0 Safari/537.36"
        }
        response = session.get(url, headers=headers)
        # Get token from Set-Cookie (XSRF-TOKEN)
        xsrf_token = response.cookies.get("XSRF-TOKEN")
        if not xsrf_token:
            return "Failed to find XSRF-TOKEN in the response"

        # Extract hidden `_token` from HTML
        soup = BeautifulSoup(response.text, "html.parser")
        hidden_token = soup.find("input", {"name": "_token"})
        if not hidden_token:
            return "Failed to find _token in HTML"

        hidden_token = hidden_token["value"]  # type: ignore

        # Set token in X-XSRF-TOKEN header
        headers["X-XSRF-TOKEN"] = xsrf_token

        payload = user.copy()
        payload["_token"] = hidden_token
        payload["order"] = order_id
        payload["phone"] = phone

        response = session.post(url, headers=headers, data=payload)

    soup = BeautifulSoup(response.text, "html.parser")

    # Debug: Save HTML to file
    if os.getenv("LOG_LEVEL") == "DEBUG":
        print("Saving response to response.html")
        with open("response.html", "w", encoding="utf-8") as f:
            f.write(response.text)

    success_message = soup.find("div", class_="alert-success")
    error_message = soup.find("div", class_="alert-danger")
    if success_message:
        return success_message.text.strip()
    elif error_message:
        return error_message.text.strip()
    else:
        return "Failed to find operation result message"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Automated PayU form submission")
    parser.add_argument("order_id", help="Order number")
    parser.add_argument("phone", help="Phone number")
    parser.add_argument(
        "user_id",
        type=int,
        nargs="?",
        default=1,
        help="User ID (default is 1)",
    )
    args = parser.parse_args()

    # Load configuration
    config_path = "config.yaml"
    config = load_config(config_path)
    result = main(config, args.order_id, args.phone, args.user_id)
    print(result)
