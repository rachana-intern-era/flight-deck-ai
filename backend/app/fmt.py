"""Human-friendly number formatting for headlines (Indian units: lakh / crore)."""


def inr(v: float | None, digits: int = 1) -> str:
    if v is None:
        return "–"
    v = float(v)
    sign = "-" if v < 0 else ""
    a = abs(v)
    if a >= 1e7:
        return f"{sign}₹{a / 1e7:,.{digits}f} Cr"
    if a >= 1e5:
        return f"{sign}₹{a / 1e5:,.{digits}f} L"
    return f"{sign}₹{a:,.0f}"


def pct(v: float | None, digits: int = 1, signed: bool = False) -> str:
    if v is None:
        return "–"
    return f"{v:+.{digits}f}%" if signed else f"{v:.{digits}f}%"


def change_word(v: float) -> str:
    return "up" if v > 0 else "down" if v < 0 else "flat"


def safe_pct(num: float, den: float) -> float | None:
    return None if not den else num / den * 100.0


def plural(n: int, word: str) -> str:
    return f"{n} {word}" + ("" if n == 1 else "s")
