"""Adaptive replay overrides: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AdaptiveReplayOverrideStatus(StrEnum):
    """Where a adaptive replay override is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class AdaptiveReplayOverride:
    """A adaptive replay override. Its code is unique within a tenant."""

    code: str
    name: str
    revision: int
    description: str
    attempts: int
    grace_days: int
    status: AdaptiveReplayOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveReplayOverrideStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveReplayOverrideStatus) -> bool:
        match self.status:
            case AdaptiveReplayOverrideStatus.IDLE:
                return next_ == AdaptiveReplayOverrideStatus.DRAINING or next_ == AdaptiveReplayOverrideStatus.STOPPED
            case AdaptiveReplayOverrideStatus.WARMING:
                return next_ == AdaptiveReplayOverrideStatus.STOPPED
            case AdaptiveReplayOverrideStatus.READY:
                match next_:
                    case AdaptiveReplayOverrideStatus.DRAINING | AdaptiveReplayOverrideStatus.STOPPED:
                        return True
                return False
            case AdaptiveReplayOverrideStatus.DRAINING:
                match next_:
                    case AdaptiveReplayOverrideStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveReplayOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive replay override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'adaptive replay override'} {self.code}"

    def adjusted_total(self) -> float:
        return round(float(self.grace_days) - float(self.attempts), 2)

    def copy(self) -> AdaptiveReplayOverride:
        return AdaptiveReplayOverride(
            code=self.code,
            name=self.name,
            revision=self.revision,
            description=self.description,
            attempts=self.attempts,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_adaptive_replay_override(code: str, name: str) -> AdaptiveReplayOverride:
    """Starts a adaptive replay override in status idle."""
    return AdaptiveReplayOverride(
        code=code,
        name=name,
        revision=0,
        description="",
        attempts=0,
        grace_days=0,
        status=AdaptiveReplayOverrideStatus.IDLE,
    )


class AdaptiveReplayOverrideRule(Protocol):
    """A rule a adaptive replay override must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveReplayOverride) -> list[str]: ...


@dataclass
class AdaptiveReplayOverrideNameLengthRule:
    max_length: int

    def check(self, item: AdaptiveReplayOverride) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveReplayOverrideRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveReplayOverride) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveReplayOverrideAllowedNameRule:
    allowed: list[str]

    def check(self, item: AdaptiveReplayOverride) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is too long"]
        return []


@dataclass
class AdaptiveReplayOverrideGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveReplayOverride) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveReplayOverrideAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveReplayOverride) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveReplayOverrideCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveReplayOverride) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveReplayOverrideValidator:
    """Runs every rule of a adaptive replay override."""

    rules: list[AdaptiveReplayOverrideRule]

    def validate(self, item: AdaptiveReplayOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveReplayOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveReplayOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_replay_override_validator() -> AdaptiveReplayOverrideValidator:
    return AdaptiveReplayOverrideValidator(
        rules=[AdaptiveReplayOverrideNameLengthRule(max_length=86400), AdaptiveReplayOverrideRequiredCodeRule(message="adaptive replay override needs this field"), AdaptiveReplayOverrideAllowedNameRule(allowed=["lenient"]), AdaptiveReplayOverrideGraceDaysRangeRule(min=80, max=3600), AdaptiveReplayOverrideAttemptsRangeRule(min=32, max=32), AdaptiveReplayOverrideCodeLengthRule(max_length=255)],
    )


class AdaptiveReplayOverrideAdjuster(Protocol):
    """One step of the adaptive replay override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveReplayOverride, value: float) -> float: ...


@dataclass
class TieredAdaptiveReplayOverrideAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveReplayOverride, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapAdaptiveReplayOverrideAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveReplayOverride, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedAdaptiveReplayOverrideAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveReplayOverride, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentAdaptiveReplayOverrideAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveReplayOverride, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveReplayOverrideEngine:
    """Runs the adaptive replay override steps in order and keeps a trace of each."""

    steps: list[AdaptiveReplayOverrideAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AdaptiveReplayOverride) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[AdaptiveReplayOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_adaptive_replay_override_engine(flags: Registry) -> AdaptiveReplayOverrideEngine:
    return AdaptiveReplayOverrideEngine(
        steps=[TieredAdaptiveReplayOverrideAdjuster(bounds=[117.0, 1381.0, 9042.0, 9391.0], rates=[1.1, 1.19, 1.18, 0.91]), CapAdaptiveReplayOverrideAdjuster(cap=13424.0), FlaggedAdaptiveReplayOverrideAdjuster(flags=flags, flag="adaptive-replay-override-regional", percent=3.8), PercentAdaptiveReplayOverrideAdjuster(percent=-22.6)],
        trace=[],
        floor=4.4,
        ceiling=97724.5,
    )


@dataclass
class AdaptiveReplayOverrideView:
    """How screens and exports show a adaptive replay override."""

    code: str
    name: str
    revision: str
    description_text: str
    attempts: str
    grace_days_text: str
    status_label: str


def to_adaptive_replay_override_view(item: AdaptiveReplayOverride) -> AdaptiveReplayOverrideView:
    return AdaptiveReplayOverrideView(
        code=truncate(item.code, 40),
        name=item.name,
        revision=str(item.revision),
        description_text=truncate(item.description, 40),
        attempts=str(item.attempts),
        grace_days_text=str(item.grace_days),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_replay_override_views(items: list[AdaptiveReplayOverride]) -> list[AdaptiveReplayOverrideView]:
    views: list[AdaptiveReplayOverrideView] = []
    for item in items:
        views.append(to_adaptive_replay_override_view(item))
    return views


def sum_adaptive_replay_override_view(view: AdaptiveReplayOverrideView) -> float:
    parsed_revision = int(view.revision)
    parsed_attempts = int(view.attempts)
    parsed_grace_days = int(view.grace_days_text)
    return float(parsed_revision) + float(parsed_attempts) + float(parsed_grace_days)


@dataclass
class AdaptiveReplayOverrideReport:
    """Totals of adaptive replay overrides by name."""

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


def build_adaptive_replay_override_report(
    title: str,
    items: list[AdaptiveReplayOverride],
    clock: Clock,
) -> AdaptiveReplayOverrideReport:
    groups: dict[str, list[AdaptiveReplayOverride]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AdaptiveReplayOverride] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_total()), 2)
        counts[key] = len(members)
    return AdaptiveReplayOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_adaptive_replay_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-replay-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_adaptive_replay_override_code(code: str) -> str:
    """Puts a adaptive replay override code in its canonical ARO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ARO-"):
        return clean
    return f"ARO-{clean.replace(' ', '-')}"
