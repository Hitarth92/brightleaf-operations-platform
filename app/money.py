"""Exact money handling. No floats anywhere."""
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation

CENT = Decimal("0.01")


class ParseError(Exception):
    """A value or file could not be parsed. Carries a human-readable reason."""


def q2(x: Decimal) -> Decimal:
    """Round half up to cents. Normalises negative zero ('-0.00') to 0.00."""
    r = Decimal(x).quantize(CENT, rounding=ROUND_HALF_UP)
    return Decimal("0.00") if r == 0 else r


def dec(s, what: str = "number") -> Decimal:
    try:
        return Decimal(str(s).strip())
    except (InvalidOperation, ValueError):
        raise ParseError(f"invalid {what}: {s!r}")


def money(s, what: str = "amount") -> Decimal:
    """Parse a decimal money string such as '4.65' (v2)."""
    return q2(dec(s, what))


def minor(v, what: str = "amount") -> Decimal:
    """Parse an integer number of cents (v3). Strings such as '4O5' are rejected."""
    if isinstance(v, bool):
        raise ParseError(f"invalid {what}: {v!r}")
    if isinstance(v, int):
        return Decimal(v) / 100
    if isinstance(v, str) and v.strip().lstrip("-").isdigit():
        return Decimal(int(v)) / 100
    raise ParseError(f"invalid {what}: {v!r}")


def tax_for(taxable: Decimal, rate_percent: Decimal) -> Decimal:
    """Tax per transaction and tax group, rounded half up to the cent."""
    return q2(taxable * rate_percent / Decimal(100))


# Tax group rates from the README business rules (T0 exempt, T1 8.00%, T2 9.50%). The price list export carries
# the same rates; this table lets the importer check each transaction before a price list has arrived.
TAX_RATES = {"T0": Decimal("0"), "T1": Decimal("8.00"), "T2": Decimal("9.50")}
