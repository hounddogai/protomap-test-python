"""Capped audit windows: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedAuditWindowStatus(StrEnum):
    """Where a capped audit window is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CappedAuditWindow:
    """One capped audit window, with what the planners need to act on it."""

    code: str
    title: str
    feature_name: str
    owner_id: str
    external_ref: str
    partition: str
    contact_email: str
    pinned: bool
    quantity: int
    status: CappedAuditWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedAuditWindowStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CappedAuditWindowStatus) -> bool:
        match self.status:
            case CappedAuditWindowStatus.PROPOSED:
                return next_ == CappedAuditWindowStatus.REJECTED or next_ == CappedAuditWindowStatus.WITHDRAWN
            case CappedAuditWindowStatus.APPROVED:
                return next_ == CappedAuditWindowStatus.REJECTED
            case CappedAuditWindowStatus.REJECTED:
                match next_:
                    case CappedAuditWindowStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: CappedAuditWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped audit window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'capped audit window'} {self.code}"

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> CappedAuditWindow:
        return CappedAuditWindow(
            code=self.code,
            title=self.title,
            feature_name=self.feature_name,
            owner_id=self.owner_id,
            external_ref=self.external_ref,
            partition=self.partition,
            contact_email=self.contact_email,
            pinned=self.pinned,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_capped_audit_window(code: str, title: str) -> CappedAuditWindow:
    """Starts a capped audit window in status proposed."""
    return CappedAuditWindow(
        code=code,
        title=title,
        feature_name="",
        owner_id="",
        external_ref="",
        partition="",
        contact_email="",
        pinned=False,
        quantity=0,
        status=CappedAuditWindowStatus.PROPOSED,
    )


class CappedAuditWindowRule(Protocol):
    """A rule a capped audit window must pass. Check returns its problems, or none."""

    def check(self, item: CappedAuditWindow) -> list[str]: ...


@dataclass
class CappedAuditWindowTitleLengthRule:
    max_length: int

    def check(self, item: CappedAuditWindow) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedAuditWindowRequiredOwnerIdRule:
    message: str

    def check(self, item: CappedAuditWindow) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedAuditWindowFeatureNameLengthRule:
    max_length: int

    def check(self, item: CappedAuditWindow) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedAuditWindowQuantityRangeRule:
    min: int
    max: int

    def check(self, item: CappedAuditWindow) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class CappedAuditWindowCodePrefixRule:
    prefix: str

    def check(self, item: CappedAuditWindow) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedAuditWindowRequiredTitleRule:
    message: str

    def check(self, item: CappedAuditWindow) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedAuditWindowValidator:
    """Runs every rule of a capped audit window."""

    rules: list[CappedAuditWindowRule]

    def validate(self, item: CappedAuditWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedAuditWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedAuditWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_audit_window_validator() -> CappedAuditWindowValidator:
    return CappedAuditWindowValidator(
        rules=[CappedAuditWindowTitleLengthRule(max_length=1000), CappedAuditWindowRequiredOwnerIdRule(message="capped audit window needs this field"), CappedAuditWindowFeatureNameLengthRule(max_length=3600), CappedAuditWindowQuantityRangeRule(min=16, max=255), CappedAuditWindowCodePrefixRule(prefix="OPS"), CappedAuditWindowRequiredTitleRule(message="capped audit window needs a value")],
    )


class CappedAuditWindowModifier(Protocol):
    """One step of the capped audit window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedAuditWindow, value: float) -> float: ...


@dataclass
class TieredCappedAuditWindowAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedAuditWindow, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingCappedAuditWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedAuditWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapCappedAuditWindowAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedAuditWindow, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CappedAuditWindowEngine:
    """Runs the capped audit window steps in order and keeps a trace of each."""

    steps: list[CappedAuditWindowModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CappedAuditWindow) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedAuditWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_capped_audit_window_engine() -> CappedAuditWindowEngine:
    return CappedAuditWindowEngine(
        steps=[TieredCappedAuditWindowAdjuster(bounds=[4639.0, 7033.0, 7971.0], rates=[0.97, 1.18, 1.14]), RoundingCappedAuditWindowAdjuster(step=5.0), CapCappedAuditWindowAdjuster(cap=41603.0)],
        trace=[],
        floor=4.1,
        ceiling=57655.6,
    )


@dataclass
class CappedAuditWindowReport:
    """Totals of capped audit windows by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_capped_audit_window_report(
    title: str,
    items: list[CappedAuditWindow],
    clock: Clock,
) -> CappedAuditWindowReport:
    groups: dict[str, list[CappedAuditWindow]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CappedAuditWindow] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return CappedAuditWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def capped_audit_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 15096.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 15096.0:
            break
        spent += amount
        accepted += 1
    return accepted


def capped_audit_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.09
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_capped_audit_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-audit-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
