"""Regional warehouse credit audits: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalWarehouseCreditAuditStatus(StrEnum):
    """Where a regional warehouse credit audit is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RegionalWarehouseCreditAudit:
    """A regional warehouse credit audit. Its code is unique within a tenant."""

    code: str
    name: str
    accuracy: float
    budget: float
    drift: float
    capacity: int
    column: str
    version: int
    retries: int
    score: float
    notes: str
    status: RegionalWarehouseCreditAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalWarehouseCreditAuditStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RegionalWarehouseCreditAuditStatus) -> bool:
        match self.status:
            case RegionalWarehouseCreditAuditStatus.DRAFT:
                return next_ == RegionalWarehouseCreditAuditStatus.ACTIVE
            case RegionalWarehouseCreditAuditStatus.PENDING:
                match next_:
                    case RegionalWarehouseCreditAuditStatus.SUSPENDED:
                        return True
                return False
            case RegionalWarehouseCreditAuditStatus.ACTIVE:
                return next_ == RegionalWarehouseCreditAuditStatus.CLOSED
            case RegionalWarehouseCreditAuditStatus.SUSPENDED:
                match next_:
                    case RegionalWarehouseCreditAuditStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalWarehouseCreditAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional warehouse credit audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def effective_exposure(self) -> float:
        return round(self.score * float(self.retries), 2)

    def copy(self) -> RegionalWarehouseCreditAudit:
        return RegionalWarehouseCreditAudit(
            code=self.code,
            name=self.name,
            accuracy=self.accuracy,
            budget=self.budget,
            drift=self.drift,
            capacity=self.capacity,
            column=self.column,
            version=self.version,
            retries=self.retries,
            score=self.score,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_regional_warehouse_credit_audit(code: str, name: str) -> RegionalWarehouseCreditAudit:
    """Starts a regional warehouse credit audit in status draft."""
    return RegionalWarehouseCreditAudit(
        code=code,
        name=name,
        accuracy=0.0,
        budget=0.0,
        drift=0.0,
        capacity=0,
        column="",
        version=0,
        retries=0,
        score=0.0,
        notes="",
        status=RegionalWarehouseCreditAuditStatus.DRAFT,
    )


class RegionalWarehouseCreditAuditRule(Protocol):
    """A rule a regional warehouse credit audit must pass. Check returns its problems, or none."""

    def check(self, item: RegionalWarehouseCreditAudit) -> list[str]: ...


@dataclass
class RegionalWarehouseCreditAuditCodePrefixRule:
    prefix: str

    def check(self, item: RegionalWarehouseCreditAudit) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalWarehouseCreditAuditRequiredCodeRule:
    message: str

    def check(self, item: RegionalWarehouseCreditAudit) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalWarehouseCreditAuditColumnLengthRule:
    max_length: int

    def check(self, item: RegionalWarehouseCreditAudit) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalWarehouseCreditAuditDriftRangeRule:
    min: float
    max: float

    def check(self, item: RegionalWarehouseCreditAudit) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalWarehouseCreditAuditBudgetRangeRule:
    min: float
    max: float

    def check(self, item: RegionalWarehouseCreditAudit) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalWarehouseCreditAuditValidator:
    """Runs every rule of a regional warehouse credit audit."""

    rules: list[RegionalWarehouseCreditAuditRule]

    def validate(self, item: RegionalWarehouseCreditAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalWarehouseCreditAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalWarehouseCreditAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_warehouse_credit_audit_validator() -> RegionalWarehouseCreditAuditValidator:
    return RegionalWarehouseCreditAuditValidator(
        rules=[RegionalWarehouseCreditAuditCodePrefixRule(prefix="REF"), RegionalWarehouseCreditAuditRequiredCodeRule(message="regional warehouse credit audit needs an entry"), RegionalWarehouseCreditAuditColumnLengthRule(max_length=16), RegionalWarehouseCreditAuditDriftRangeRule(min=8.0, max=1182.2), RegionalWarehouseCreditAuditBudgetRangeRule(min=8.0, max=2695.3)],
    )


class RegionalWarehouseCreditAuditModifier(Protocol):
    """One step of the regional warehouse credit audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalWarehouseCreditAudit, value: float) -> float: ...


@dataclass
class TieredRegionalWarehouseCreditAuditAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalWarehouseCreditAudit, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedRegionalWarehouseCreditAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalWarehouseCreditAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameRegionalWarehouseCreditAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: RegionalWarehouseCreditAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapRegionalWarehouseCreditAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalWarehouseCreditAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RegionalWarehouseCreditAuditVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: RegionalWarehouseCreditAudit, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class RegionalWarehouseCreditAuditEngine:
    """Runs the regional warehouse credit audit steps in order and keeps a trace of each."""

    steps: list[RegionalWarehouseCreditAuditModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RegionalWarehouseCreditAudit) -> float:
        current = item.effective_exposure()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalWarehouseCreditAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_regional_warehouse_credit_audit_engine(flags: Registry) -> RegionalWarehouseCreditAuditEngine:
    return RegionalWarehouseCreditAuditEngine(
        steps=[TieredRegionalWarehouseCreditAuditAdjuster(bounds=[603.0, 1080.0], rates=[0.84, 1.03]), FlaggedRegionalWarehouseCreditAuditAdjuster(flags=flags, flag="regional-warehouse-credit-audit-weighted", percent=-1.8), NameRegionalWarehouseCreditAuditAdjuster(factors={"east": 0.7, "north": 0.95}), CapRegionalWarehouseCreditAuditAdjuster(cap=32173.0), RegionalWarehouseCreditAuditVersionOffsetAdjuster(weight=0.34)],
        trace=[],
        floor=3.5,
        ceiling=63658.2,
    )


@dataclass
class RegionalWarehouseCreditAuditView:
    """How screens and exports show a regional warehouse credit audit."""

    code_text: str
    name: str
    accuracy: str
    budget: str
    drift: str
    capacity: str
    column_text: str
    version_text: str
    retries_text: str
    score: str
    notes: str
    status_label: str


def to_regional_warehouse_credit_audit_view(item: RegionalWarehouseCreditAudit) -> RegionalWarehouseCreditAuditView:
    return RegionalWarehouseCreditAuditView(
        code_text=item.code,
        name=truncate(item.name, 64),
        accuracy=format(item.accuracy, ".2f"),
        budget=format(item.budget, ".2f"),
        drift=format(item.drift, ".2f"),
        capacity=str(item.capacity),
        column_text=truncate(item.column, 64),
        version_text=str(item.version),
        retries_text=str(item.retries),
        score=format(item.score, ".2f"),
        notes=truncate(item.notes, 40),
        status_label=f"{item.status}".upper(),
    )


def to_regional_warehouse_credit_audit_views(
    items: list[RegionalWarehouseCreditAudit],
) -> list[RegionalWarehouseCreditAuditView]:
    views: list[RegionalWarehouseCreditAuditView] = []
    for item in items:
        views.append(to_regional_warehouse_credit_audit_view(item))
    return views


def sum_regional_warehouse_credit_audit_view(view: RegionalWarehouseCreditAuditView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_budget = float(view.budget)
    parsed_drift = float(view.drift)
    return parsed_accuracy + parsed_budget + parsed_drift


@dataclass
class RegionalWarehouseCreditAuditReport:
    """Totals of regional warehouse credit audits by name."""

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


def build_regional_warehouse_credit_audit_report(
    title: str,
    items: list[RegionalWarehouseCreditAudit],
    clock: Clock,
) -> RegionalWarehouseCreditAuditReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return RegionalWarehouseCreditAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_regional_warehouse_credit_audit_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def regional_warehouse_credit_audit_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
