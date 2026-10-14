"""Regional check run targets: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RegionalCheckRunTargetStatus(StrEnum):
    """Where a regional check run target is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RegionalCheckRunTarget:
    """A regional check run target as the check run team keeps it."""

    code: str
    title: str
    owner_id: str
    summary: str
    attempts: int
    status: RegionalCheckRunTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalCheckRunTargetStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RegionalCheckRunTargetStatus) -> bool:
        match self.status:
            case RegionalCheckRunTargetStatus.PROPOSED:
                return next_ == RegionalCheckRunTargetStatus.APPROVED
            case RegionalCheckRunTargetStatus.APPROVED:
                return next_ == RegionalCheckRunTargetStatus.REJECTED or next_ == RegionalCheckRunTargetStatus.WITHDRAWN
            case RegionalCheckRunTargetStatus.REJECTED:
                return next_ == RegionalCheckRunTargetStatus.WITHDRAWN
        return False

    def move_to(self, next_: RegionalCheckRunTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional check run target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def measured_value(self) -> float:
        return float(self.attempts)

    def copy(self) -> RegionalCheckRunTarget:
        return RegionalCheckRunTarget(
            code=self.code,
            title=self.title,
            owner_id=self.owner_id,
            summary=self.summary,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_regional_check_run_target(code: str, title: str) -> RegionalCheckRunTarget:
    """Starts a regional check run target in status proposed."""
    return RegionalCheckRunTarget(
        code=code,
        title=title,
        owner_id="",
        summary="",
        attempts=0,
        status=RegionalCheckRunTargetStatus.PROPOSED,
    )


class RegionalCheckRunTargetRule(Protocol):
    """A rule a regional check run target must pass. Check returns its problems, or none."""

    def check(self, item: RegionalCheckRunTarget) -> list[str]: ...


@dataclass
class RegionalCheckRunTargetRequiredSummaryRule:
    message: str

    def check(self, item: RegionalCheckRunTarget) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalCheckRunTargetSummaryLengthRule:
    max_length: int

    def check(self, item: RegionalCheckRunTarget) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalCheckRunTargetCodePrefixRule:
    prefix: str

    def check(self, item: RegionalCheckRunTarget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalCheckRunTargetRequiredOwnerIdRule:
    message: str

    def check(self, item: RegionalCheckRunTarget) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalCheckRunTargetAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: RegionalCheckRunTarget) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class RegionalCheckRunTargetValidator:
    """Runs every rule of a regional check run target."""

    rules: list[RegionalCheckRunTargetRule]

    def validate(self, item: RegionalCheckRunTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalCheckRunTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalCheckRunTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_check_run_target_validator() -> RegionalCheckRunTargetValidator:
    return RegionalCheckRunTargetValidator(
        rules=[RegionalCheckRunTargetRequiredSummaryRule(message="regional check run target needs a value"), RegionalCheckRunTargetSummaryLengthRule(max_length=32), RegionalCheckRunTargetCodePrefixRule(prefix="X"), RegionalCheckRunTargetRequiredOwnerIdRule(message="regional check run target needs a value"), RegionalCheckRunTargetAttemptsRangeRule(min=3600, max=86400)],
    )


class RegionalCheckRunTargetModifier(Protocol):
    """One step of the regional check run target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalCheckRunTarget, value: float) -> float: ...


@dataclass
class TieredRegionalCheckRunTargetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalCheckRunTarget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RegionalCheckRunTargetAttemptsOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus attempts times {self.weight}"

    def adjust(self, item: RegionalCheckRunTarget, value: float) -> float:
        return value + float(item.attempts) * self.weight


@dataclass
class FlaggedRegionalCheckRunTargetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalCheckRunTarget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapRegionalCheckRunTargetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalCheckRunTarget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumRegionalCheckRunTargetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalCheckRunTarget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RegionalCheckRunTargetEngine:
    """Runs the regional check run target steps in order and keeps a trace of each."""

    steps: list[RegionalCheckRunTargetModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RegionalCheckRunTarget) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[RegionalCheckRunTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_regional_check_run_target_engine(flags: Registry) -> RegionalCheckRunTargetEngine:
    return RegionalCheckRunTargetEngine(
        steps=[TieredRegionalCheckRunTargetAdjuster(bounds=[839.0, 2422.0, 7280.0], rates=[1.02, 1.04, 0.85]), RegionalCheckRunTargetAttemptsOffsetAdjuster(weight=1.89), FlaggedRegionalCheckRunTargetAdjuster(flags=flags, flag="regional-check-run-target-tiered", percent=-6.2), CapRegionalCheckRunTargetAdjuster(cap=6949.0), MinimumRegionalCheckRunTargetAdjuster(minimum=41.4)],
        trace=[],
        floor=2.0,
        ceiling=13125.0,
    )


@dataclass
class RegionalCheckRunTargetView:
    """How screens and exports show a regional check run target."""

    code: str
    title_text: str
    owner_id: str
    summary: str
    attempts: str
    status_label: str


def to_regional_check_run_target_view(item: RegionalCheckRunTarget) -> RegionalCheckRunTargetView:
    return RegionalCheckRunTargetView(
        code=item.code,
        title_text=item.title,
        owner_id=item.owner_id,
        summary=truncate(item.summary, 64),
        attempts=str(item.attempts),
        status_label=f"{item.status}".upper(),
    )


def to_regional_check_run_target_views(items: list[RegionalCheckRunTarget]) -> list[RegionalCheckRunTargetView]:
    views: list[RegionalCheckRunTargetView] = []
    for item in items:
        views.append(to_regional_check_run_target_view(item))
    return views


def sum_regional_check_run_target_view(view: RegionalCheckRunTargetView) -> float:
    parsed_attempts = int(view.attempts)
    return float(parsed_attempts)


def probe_regional_check_run_target() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-check-run-target")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_regional_check_run_target_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def regional_check_run_target_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 6471.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 6471.0:
            break
        spent += amount
        accepted += 1
    return accepted


def regional_check_run_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400
