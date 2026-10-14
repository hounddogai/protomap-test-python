"""Legacy guardrail checkpoints: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyGuardrailCheckpointStatus(StrEnum):
    """Where a legacy guardrail checkpoint is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LegacyGuardrailCheckpoint:
    """A legacy guardrail checkpoint. Its code is unique within a tenant."""

    code: str
    label: str
    retries: int
    timezone: str
    version: int
    summary: str
    attempts: int
    maximum: float
    status: LegacyGuardrailCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyGuardrailCheckpointStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LegacyGuardrailCheckpointStatus) -> bool:
        match self.status:
            case LegacyGuardrailCheckpointStatus.OPEN:
                return next_ == LegacyGuardrailCheckpointStatus.ARCHIVED
            case LegacyGuardrailCheckpointStatus.IN_REVIEW:
                match next_:
                    case LegacyGuardrailCheckpointStatus.ARCHIVED:
                        return True
                return False
            case LegacyGuardrailCheckpointStatus.RESOLVED:
                match next_:
                    case LegacyGuardrailCheckpointStatus.REOPENED | LegacyGuardrailCheckpointStatus.ARCHIVED:
                        return True
                return False
            case LegacyGuardrailCheckpointStatus.REOPENED:
                return next_ == LegacyGuardrailCheckpointStatus.ARCHIVED
        return False

    def move_to(self, next_: LegacyGuardrailCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy guardrail checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_exposure(self) -> float:
        return round(float(self.version) - float(self.attempts), 2)

    def copy(self) -> LegacyGuardrailCheckpoint:
        return LegacyGuardrailCheckpoint(
            code=self.code,
            label=self.label,
            retries=self.retries,
            timezone=self.timezone,
            version=self.version,
            summary=self.summary,
            attempts=self.attempts,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_legacy_guardrail_checkpoint(code: str, label: str) -> LegacyGuardrailCheckpoint:
    """Starts a legacy guardrail checkpoint in status open."""
    return LegacyGuardrailCheckpoint(
        code=code,
        label=label,
        retries=0,
        timezone="",
        version=0,
        summary="",
        attempts=0,
        maximum=0.0,
        status=LegacyGuardrailCheckpointStatus.OPEN,
    )


class LegacyGuardrailCheckpointRule(Protocol):
    """A rule a legacy guardrail checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: LegacyGuardrailCheckpoint) -> list[str]: ...


@dataclass
class LegacyGuardrailCheckpointRequiredSummaryRule:
    message: str

    def check(self, item: LegacyGuardrailCheckpoint) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyGuardrailCheckpointAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: LegacyGuardrailCheckpoint) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class LegacyGuardrailCheckpointRequiredLabelRule:
    message: str

    def check(self, item: LegacyGuardrailCheckpoint) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyGuardrailCheckpointRequiredCodeRule:
    message: str

    def check(self, item: LegacyGuardrailCheckpoint) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyGuardrailCheckpointAllowedTimezoneRule:
    allowed: list[str]

    def check(self, item: LegacyGuardrailCheckpoint) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.timezone) in self.allowed:
            return [f"timezone {item.timezone} is unknown"]
        return []


@dataclass
class LegacyGuardrailCheckpointCodePrefixRule:
    prefix: str

    def check(self, item: LegacyGuardrailCheckpoint) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyGuardrailCheckpointValidator:
    """Runs every rule of a legacy guardrail checkpoint."""

    rules: list[LegacyGuardrailCheckpointRule]

    def validate(self, item: LegacyGuardrailCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyGuardrailCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyGuardrailCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_guardrail_checkpoint_validator() -> LegacyGuardrailCheckpointValidator:
    return LegacyGuardrailCheckpointValidator(
        rules=[LegacyGuardrailCheckpointRequiredSummaryRule(message="legacy guardrail checkpoint needs an entry"), LegacyGuardrailCheckpointAttemptsRangeRule(min=32, max=3600), LegacyGuardrailCheckpointRequiredLabelRule(message="legacy guardrail checkpoint needs this field"), LegacyGuardrailCheckpointRequiredCodeRule(message="legacy guardrail checkpoint needs an entry"), LegacyGuardrailCheckpointAllowedTimezoneRule(allowed=["global", "adaptive"]), LegacyGuardrailCheckpointCodePrefixRule(prefix="ACM")],
    )


class LegacyGuardrailCheckpointModifier(Protocol):
    """One step of the legacy guardrail checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyGuardrailCheckpoint, value: float) -> float: ...


@dataclass
class FlaggedLegacyGuardrailCheckpointAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyGuardrailCheckpoint, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredLegacyGuardrailCheckpointAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyGuardrailCheckpoint, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapLegacyGuardrailCheckpointAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyGuardrailCheckpoint, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LabelLegacyGuardrailCheckpointAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: LegacyGuardrailCheckpoint, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentLegacyGuardrailCheckpointAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyGuardrailCheckpoint, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LegacyGuardrailCheckpointEngine:
    """Runs the legacy guardrail checkpoint steps in order and keeps a trace of each."""

    steps: list[LegacyGuardrailCheckpointModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LegacyGuardrailCheckpoint) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyGuardrailCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_legacy_guardrail_checkpoint_engine(flags: Registry) -> LegacyGuardrailCheckpointEngine:
    return LegacyGuardrailCheckpointEngine(
        steps=[FlaggedLegacyGuardrailCheckpointAdjuster(flags=flags, flag="legacy-guardrail-checkpoint-batched", percent=-0.0), TieredLegacyGuardrailCheckpointAdjuster(bounds=[6080.0, 8646.0, 8858.0, 9697.0], rates=[0.96, 0.99, 1.16, 0.98]), CapLegacyGuardrailCheckpointAdjuster(cap=33089.0), LabelLegacyGuardrailCheckpointAdjuster(factors={"central": 1.22, "online": 1.32}), PercentLegacyGuardrailCheckpointAdjuster(percent=-10.3)],
        trace=[],
        floor=3.2,
        ceiling=76918.8,
    )


@dataclass
class LegacyGuardrailCheckpointReport:
    """Totals of legacy guardrail checkpoints by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_legacy_guardrail_checkpoint_report(
    title: str,
    items: list[LegacyGuardrailCheckpoint],
    clock: Clock,
) -> LegacyGuardrailCheckpointReport:
    groups: dict[str, list[LegacyGuardrailCheckpoint]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyGuardrailCheckpoint] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return LegacyGuardrailCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_legacy_guardrail_checkpoint() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-guardrail-checkpoint")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def legacy_guardrail_checkpoint_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 58638.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 58638.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_legacy_guardrail_checkpoint(score: float) -> str:
    """Names the band a legacy guardrail checkpoint score falls in."""
    if score < 23.8:
        return "critical"
    if score < 43.5:
        return "medium"
    if score < 78.8:
        return "low"
    if score < 88.4:
        return "ok"
    return "minimal"
