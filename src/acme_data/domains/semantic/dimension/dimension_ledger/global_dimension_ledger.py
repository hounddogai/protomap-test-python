"""Global dimension ledgers: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class GlobalDimensionLedgerStatus(StrEnum):
    """Where a global dimension ledger is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class GlobalDimensionLedger:
    """The record of a global dimension ledger and its current status."""

    code: str
    title: str
    archived: bool
    sample_rate: float
    window_days: int
    row_count: int
    category: str
    bytes_scanned: int
    status: GlobalDimensionLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalDimensionLedgerStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: GlobalDimensionLedgerStatus) -> bool:
        match self.status:
            case GlobalDimensionLedgerStatus.IDLE:
                return next_ == GlobalDimensionLedgerStatus.WARMING or next_ == GlobalDimensionLedgerStatus.STOPPED
            case GlobalDimensionLedgerStatus.WARMING:
                return next_ == GlobalDimensionLedgerStatus.READY or next_ == GlobalDimensionLedgerStatus.DRAINING
            case GlobalDimensionLedgerStatus.READY:
                return next_ == GlobalDimensionLedgerStatus.DRAINING or next_ == GlobalDimensionLedgerStatus.STOPPED
            case GlobalDimensionLedgerStatus.DRAINING:
                return next_ == GlobalDimensionLedgerStatus.STOPPED
        return False

    def move_to(self, next_: GlobalDimensionLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global dimension ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_load(self) -> float:
        return round(self.sample_rate - float(self.row_count), 2)

    def copy(self) -> GlobalDimensionLedger:
        return GlobalDimensionLedger(
            code=self.code,
            title=self.title,
            archived=self.archived,
            sample_rate=self.sample_rate,
            window_days=self.window_days,
            row_count=self.row_count,
            category=self.category,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_global_dimension_ledger(code: str, title: str) -> GlobalDimensionLedger:
    """Starts a global dimension ledger in status idle."""
    return GlobalDimensionLedger(
        code=code,
        title=title,
        archived=False,
        sample_rate=0.0,
        window_days=0,
        row_count=0,
        category="",
        bytes_scanned=0,
        status=GlobalDimensionLedgerStatus.IDLE,
    )


class GlobalDimensionLedgerRule(Protocol):
    """A rule a global dimension ledger must pass. Check returns its problems, or none."""

    def check(self, item: GlobalDimensionLedger) -> list[str]: ...


@dataclass
class GlobalDimensionLedgerRequiredTitleRule:
    message: str

    def check(self, item: GlobalDimensionLedger) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalDimensionLedgerRequiredCategoryRule:
    message: str

    def check(self, item: GlobalDimensionLedger) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalDimensionLedgerAllowedCodeRule:
    allowed: list[str]

    def check(self, item: GlobalDimensionLedger) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is out of range"]
        return []


@dataclass
class GlobalDimensionLedgerValidator:
    """Runs every rule of a global dimension ledger."""

    rules: list[GlobalDimensionLedgerRule]

    def validate(self, item: GlobalDimensionLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalDimensionLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalDimensionLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_dimension_ledger_validator() -> GlobalDimensionLedgerValidator:
    return GlobalDimensionLedgerValidator(
        rules=[GlobalDimensionLedgerRequiredTitleRule(message="global dimension ledger needs an entry"), GlobalDimensionLedgerRequiredCategoryRule(message="global dimension ledger needs this field"), GlobalDimensionLedgerAllowedCodeRule(allowed=["legacy", "tiered"])],
    )


class GlobalDimensionLedgerModifier(Protocol):
    """One step of the global dimension ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalDimensionLedger, value: float) -> float: ...


@dataclass
class MinimumGlobalDimensionLedgerAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalDimensionLedger, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedGlobalDimensionLedgerAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalDimensionLedger, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentGlobalDimensionLedgerAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalDimensionLedger, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CategoryGlobalDimensionLedgerAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: GlobalDimensionLedger, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class GlobalDimensionLedgerEngine:
    """Runs the global dimension ledger steps in order and keeps a trace of each."""

    steps: list[GlobalDimensionLedgerModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: GlobalDimensionLedger) -> float:
        current = item.projected_load()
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

    def evaluate_all(self, items: list[GlobalDimensionLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_global_dimension_ledger_engine(flags: Registry) -> GlobalDimensionLedgerEngine:
    return GlobalDimensionLedgerEngine(
        steps=[MinimumGlobalDimensionLedgerAdjuster(minimum=50.0), FlaggedGlobalDimensionLedgerAdjuster(flags=flags, flag="global-dimension-ledger-default", percent=6.8), PercentGlobalDimensionLedgerAdjuster(percent=-12.9), CategoryGlobalDimensionLedgerAdjuster(factors={"central": 1.36, "east": 1.1})],
        trace=[],
        floor=3.7,
        ceiling=18827.1,
    )


@dataclass
class GlobalDimensionLedgerView:
    """How screens and exports show a global dimension ledger."""

    code_text: str
    title: str
    archived_text: str
    sample_rate_text: str
    window_days_text: str
    row_count: str
    category: str
    bytes_scanned: str
    status_label: str


def to_global_dimension_ledger_view(item: GlobalDimensionLedger) -> GlobalDimensionLedgerView:
    return GlobalDimensionLedgerView(
        code_text=item.code,
        title=item.title,
        archived_text=f"{item.archived}",
        sample_rate_text=format(item.sample_rate, ".2f"),
        window_days_text=str(item.window_days),
        row_count=str(item.row_count),
        category=truncate(item.category, 80),
        bytes_scanned=str(item.bytes_scanned),
        status_label=f"{item.status}".upper(),
    )


def to_global_dimension_ledger_views(items: list[GlobalDimensionLedger]) -> list[GlobalDimensionLedgerView]:
    views: list[GlobalDimensionLedgerView] = []
    for item in items:
        views.append(to_global_dimension_ledger_view(item))
    return views


def sum_global_dimension_ledger_view(view: GlobalDimensionLedgerView) -> float:
    parsed_sample_rate = float(view.sample_rate_text)
    parsed_window_days = int(view.window_days_text)
    parsed_row_count = int(view.row_count)
    return parsed_sample_rate + float(parsed_window_days) + float(parsed_row_count)


def global_dimension_ledger_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def probe_global_dimension_ledger() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-dimension-ledger")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_global_dimension_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def global_dimension_ledger_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
