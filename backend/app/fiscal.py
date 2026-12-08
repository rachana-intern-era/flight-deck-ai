"""Indian fiscal calendar helpers (FY runs April -> March; FY27 = Apr 2026 - Mar 2027)."""
from dataclasses import dataclass
from datetime import date, timedelta


@dataclass(frozen=True)
class FiscalQuarter:
    fy: int        # FY27 -> 2027
    q: int         # 1..4

    @property
    def start(self) -> date:
        m = 4 + (self.q - 1) * 3
        y = self.fy - 1
        if m > 12:
            m -= 12
            y += 1
        return date(y, m, 1)

    @property
    def end(self) -> date:
        nxt = self.next().start
        return nxt - timedelta(days=1)

    @property
    def label(self) -> str:
        return f"Q{self.q} FY{str(self.fy)[-2:]}"

    @property
    def months_label(self) -> str:
        return f"{self.start:%b}–{self.end:%b %Y}"

    def months(self) -> list[date]:
        s = self.start
        return [add_months(s, i) for i in range(3)]

    def prev(self) -> "FiscalQuarter":
        return FiscalQuarter(self.fy - 1, 4) if self.q == 1 else FiscalQuarter(self.fy, self.q - 1)

    def next(self) -> "FiscalQuarter":
        return FiscalQuarter(self.fy + 1, 1) if self.q == 4 else FiscalQuarter(self.fy, self.q + 1)


def add_months(d: date, n: int) -> date:
    m = d.month - 1 + n
    return date(d.year + m // 12, m % 12 + 1, 1)


def month_start(d: date) -> date:
    return date(d.year, d.month, 1)


def month_end(d: date) -> date:
    return add_months(month_start(d), 1) - timedelta(days=1)


def quarter_of(d: date) -> FiscalQuarter:
    fy = d.year + 1 if d.month >= 4 else d.year
    q = ((d.month - 4) % 12) // 3 + 1
    return FiscalQuarter(fy, q)


def fy_start(fy: int) -> date:
    return date(fy - 1, 4, 1)


def months_elapsed_in_quarter(as_of: date) -> int:
    """Months of the current quarter that have revenue recognized (incl. current month)."""
    fq = quarter_of(as_of)
    return (as_of.year - fq.start.year) * 12 + as_of.month - fq.start.month + 1


def fraction_of_quarter_elapsed(as_of: date) -> float:
    fq = quarter_of(as_of)
    total = (fq.end - fq.start).days + 1
    return ((as_of - fq.start).days + 1) / total
