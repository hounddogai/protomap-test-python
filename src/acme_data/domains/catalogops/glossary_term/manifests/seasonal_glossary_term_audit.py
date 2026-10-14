"""Seasonal glossary term audits: the record, its calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SeasonalGlossaryTermAuditStatus(StrEnum):
    """Where a seasonal glossary term audit is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class SeasonalGlossaryTermAudit:
    """One seasonal glossary term audit, with what the planners need to act on it."""

    code: str
    name: str
    quantity: int
    limit: int
    active: bool
    budget: float
    column: str
    version: int
    status: SeasonalGlossaryTermAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalGlossaryTermAuditStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: SeasonalGlossaryTermAuditStatus) -> bool:
        match self.status:
            case SeasonalGlossaryTermAuditStatus.DRAFT:
                match next_:
                    case SeasonalGlossaryTermAuditStatus.ACTIVE:
                        return True
                return False
            case SeasonalGlossaryTermAuditStatus.PENDING:
                match next_:
                    case SeasonalGlossaryTermAuditStatus.SUSPENDED | SeasonalGlossaryTermAuditStatus.CLOSED:
                        return True
                return False
            case SeasonalGlossaryTermAuditStatus.ACTIVE:
                return next_ == SeasonalGlossaryTermAuditStatus.CLOSED
            case SeasonalGlossaryTermAuditStatus.SUSPENDED:
                match next_:
                    case SeasonalGlossaryTermAuditStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalGlossaryTermAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal glossary term audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def projected_exposure(self) -> float:
        return round(float(self.quantity) * float(self.version), 2)

    def copy(self) -> SeasonalGlossaryTermAudit:
        return SeasonalGlossaryTermAudit(
            code=self.code,
            name=self.name,
            quantity=self.quantity,
            limit=self.limit,
            active=self.active,
            budget=self.budget,
            column=self.column,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_seasonal_glossary_term_audit(code: str, name: str) -> SeasonalGlossaryTermAudit:
    """Starts a seasonal glossary term audit in status draft."""
    return SeasonalGlossaryTermAudit(
        code=code,
        name=name,
        quantity=0,
        limit=0,
        active=False,
        budget=0.0,
        column="",
        version=0,
        status=SeasonalGlossaryTermAuditStatus.DRAFT,
    )


class SeasonalGlossaryTermAuditFactor(Protocol):
    """One step of the seasonal glossary term audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalGlossaryTermAudit, value: float) -> float: ...


@dataclass
class MinimumSeasonalGlossaryTermAuditAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalGlossaryTermAudit, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class NameSeasonalGlossaryTermAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: SeasonalGlossaryTermAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapSeasonalGlossaryTermAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalGlossaryTermAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedSeasonalGlossaryTermAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalGlossaryTermAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingSeasonalGlossaryTermAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalGlossaryTermAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SeasonalGlossaryTermAuditBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: SeasonalGlossaryTermAudit, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class SeasonalGlossaryTermAuditEngine:
    """Runs the seasonal glossary term audit steps in order and keeps a trace of each."""

    steps: list[SeasonalGlossaryTermAuditFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SeasonalGlossaryTermAudit) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalGlossaryTermAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_seasonal_glossary_term_audit_engine(flags: Registry) -> SeasonalGlossaryTermAuditEngine:
    return SeasonalGlossaryTermAuditEngine(
        steps=[MinimumSeasonalGlossaryTermAuditAdjuster(minimum=4.9), NameSeasonalGlossaryTermAuditAdjuster(factors={"retail": 0.84}), CapSeasonalGlossaryTermAuditAdjuster(cap=22652.0), FlaggedSeasonalGlossaryTermAuditAdjuster(flags=flags, flag="seasonal-glossary-term-audit-legacy", percent=-8.1), RoundingSeasonalGlossaryTermAuditAdjuster(step=0.1), SeasonalGlossaryTermAuditBudgetOffsetAdjuster(weight=0.23)],
        trace=[],
        floor=1.3,
        ceiling=52107.6,
    )


@dataclass
class SeasonalGlossaryTermAuditView:
    """How screens and exports show a seasonal glossary term audit."""

    code: str
    name: str
    quantity_text: str
    limit: str
    active: str
    budget: str
    column: str
    version: str
    status_label: str


def to_seasonal_glossary_term_audit_view(item: SeasonalGlossaryTermAudit) -> SeasonalGlossaryTermAuditView:
    return SeasonalGlossaryTermAuditView(
        code=truncate(item.code, 80),
        name=truncate(item.name, 80),
        quantity_text=str(item.quantity),
        limit=str(item.limit),
        active=f"{item.active}",
        budget=format(item.budget, ".2f"),
        column=item.column,
        version=str(item.version),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_glossary_term_audit_views(
    items: list[SeasonalGlossaryTermAudit],
) -> list[SeasonalGlossaryTermAuditView]:
    views: list[SeasonalGlossaryTermAuditView] = []
    for item in items:
        views.append(to_seasonal_glossary_term_audit_view(item))
    return views


def sum_seasonal_glossary_term_audit_view(view: SeasonalGlossaryTermAuditView) -> float:
    parsed_quantity = int(view.quantity_text)
    parsed_limit = int(view.limit)
    parsed_budget = float(view.budget)
    return float(parsed_quantity) + float(parsed_limit) + parsed_budget


@dataclass
class SeasonalGlossaryTermAuditReport:
    """Totals of seasonal glossary term audits by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_seasonal_glossary_term_audit_report(
    title: str,
    items: list[SeasonalGlossaryTermAudit],
    clock: Clock,
) -> SeasonalGlossaryTermAuditReport:
    groups: dict[str, list[SeasonalGlossaryTermAudit]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalGlossaryTermAudit] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return SeasonalGlossaryTermAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def seasonal_glossary_term_audit_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def merge_seasonal_glossary_term_audit_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_seasonal_glossary_term_audit() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-glossary-term-audit")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def seasonal_glossary_term_audit_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 84282.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 84282.0:
            break
        spent += amount
        accepted += 1
    return accepted
