import re
from typing import Any

# A KRA PIN: A (individual) or P (company), nine digits, one letter.
_KRA_PIN = re.compile(r"(?<![A-Z0-9])[AP]\d{9}[A-Z](?![A-Z0-9])")

_PLACEHOLDERS = {"APPLIED", "APPLIED FOR", "PENDING"}


def find_kra_pin(value: Any) -> str:
    """The well-formed KRA PIN held in a SAP text field, or "" when there is none."""
    if value is None:
        return ""
    text = str(value).upper()
    match = _KRA_PIN.search(text)
    if match:
        return match.group(0)
    compact = re.sub(r"\s+", "", text)
    return compact if _KRA_PIN.fullmatch(compact) else ""


def is_placeholder_pin(value: Any) -> bool:
    """True for a blank, or filler typed to get past a mandatory field ("N/A", "-", "1")."""
    text = str(value or "").strip().upper()
    return len(text) < 5 or text in _PLACEHOLDERS


def is_pin_attempt(value: Any) -> bool:
    """
    True when the text is meant to be a PIN, even a mistyped one.

    A mistyped PIN must stay visible so it is reported as a PIN Mismatch. Text that cannot
    be a PIN (e.g. an old VAT registration number) may be replaced by a real one.
    """
    return not is_placeholder_pin(value) and str(value).strip().upper().startswith(("A", "P"))
