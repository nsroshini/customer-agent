"""Helpers to keep personal data out of logs."""


def mask_email(email: str) -> str:
    """'alice@example.com' -> 'a***@example.com'."""
    local, sep, domain = email.partition("@")
    if not sep:
        return "***"
    return f"{local[:1]}***@{domain}"
