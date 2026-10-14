"""Adaptive domain schedules: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AdaptiveDomainScheduleStatus(StrEnum):
    """Where a adaptive domain schedule is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class AdaptiveDomainSchedule:
    """A adaptive domain schedule as the domain team keeps it."""

    code: str
    label: str
    active: bool
    threshold: float
    dataset_id: str
    status: AdaptiveDomainScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveDomainScheduleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveDomainScheduleStatus) -> bool:
        match self.status:
            case AdaptiveDomainScheduleStatus.CREATED:
                return next_ == AdaptiveDomainScheduleStatus.VALIDATED or next_ == AdaptiveDomainScheduleStatus.RETIRED
            case AdaptiveDomainScheduleStatus.VALIDATED:
                match next_:
                    case AdaptiveDomainScheduleStatus.PUBLISHED | AdaptiveDomainScheduleStatus.RETIRED:
                        return True
                return False
            case AdaptiveDomainScheduleStatus.PUBLISHED:
                return next_ == AdaptiveDomainScheduleStatus.RETIRED
        return False

    def move_to(self, next_: AdaptiveDomainScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive domain schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def measured_value(self) -> float:
        return self.threshold

    def copy(self) -> AdaptiveDomainSchedule:
        return AdaptiveDomainSchedule(
            code=self.code,
            label=self.label,
            active=self.active,
            threshold=self.threshold,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_adaptive_domain_schedule(code: str, label: str) -> AdaptiveDomainSchedule:
    """Starts a adaptive domain schedule in status created."""
    return AdaptiveDomainSchedule(
        code=code,
        label=label,
        active=False,
        threshold=0.0,
        dataset_id="",
        status=AdaptiveDomainScheduleStatus.CREATED,
    )


class AdaptiveDomainScheduleRule(Protocol):
    """A rule a adaptive domain schedule must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveDomainSchedule) -> list[str]: ...


@dataclass
class AdaptiveDomainScheduleLabelLengthRule:
    max_length: int

    def check(self, item: AdaptiveDomainSchedule) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveDomainScheduleCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveDomainSchedule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveDomainScheduleThresholdRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveDomainSchedule) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveDomainScheduleValidator:
    """Runs every rule of a adaptive domain schedule."""

    rules: list[AdaptiveDomainScheduleRule]

    def validate(self, item: AdaptiveDomainSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveDomainSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveDomainSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_domain_schedule_validator() -> AdaptiveDomainScheduleValidator:
    return AdaptiveDomainScheduleValidator(
        rules=[AdaptiveDomainScheduleLabelLengthRule(max_length=1000), AdaptiveDomainScheduleCodeLengthRule(max_length=86400), AdaptiveDomainScheduleThresholdRangeRule(min=8.6, max=2427.6)],
    )


class AdaptiveDomainScheduleModifier(Protocol):
    """One step of the adaptive domain schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveDomainSchedule, value: float) -> float: ...


@dataclass
class AdaptiveDomainScheduleThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: AdaptiveDomainSchedule, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class LabelAdaptiveDomainScheduleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: AdaptiveDomainSchedule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumAdaptiveDomainScheduleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveDomainSchedule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedAdaptiveDomainScheduleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveDomainSchedule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveDomainScheduleEngine:
    """Runs the adaptive domain schedule steps in order and keeps a trace of each."""

    steps: list[AdaptiveDomainScheduleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AdaptiveDomainSchedule) -> float:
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

    def evaluate_all(self, items: list[AdaptiveDomainSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_adaptive_domain_schedule_engine(flags: Registry) -> AdaptiveDomainScheduleEngine:
    return AdaptiveDomainScheduleEngine(
        steps=[AdaptiveDomainScheduleThresholdOffsetAdjuster(weight=0.45), LabelAdaptiveDomainScheduleAdjuster(factors={"south": 1.23, "online": 1.1}), MinimumAdaptiveDomainScheduleAdjuster(minimum=27.5), FlaggedAdaptiveDomainScheduleAdjuster(flags=flags, flag="adaptive-domain-schedule-seasonal", percent=-7.9)],
        trace=[],
        floor=1.0,
        ceiling=84236.5,
    )


@dataclass
class AdaptiveDomainScheduleView:
    """How screens and exports show a adaptive domain schedule."""

    code_text: str
    label_text: str
    active: str
    threshold: str
    dataset_id: str
    status_label: str


def to_adaptive_domain_schedule_view(item: AdaptiveDomainSchedule) -> AdaptiveDomainScheduleView:
    return AdaptiveDomainScheduleView(
        code_text=item.code,
        label_text=item.label,
        active=f"{item.active}",
        threshold=format(item.threshold, ".2f"),
        dataset_id=item.dataset_id,
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_domain_schedule_views(items: list[AdaptiveDomainSchedule]) -> list[AdaptiveDomainScheduleView]:
    views: list[AdaptiveDomainScheduleView] = []
    for item in items:
        views.append(to_adaptive_domain_schedule_view(item))
    return views


def sum_adaptive_domain_schedule_view(view: AdaptiveDomainScheduleView) -> float:
    parsed_threshold = float(view.threshold)
    return parsed_threshold


@dataclass
class AdaptiveDomainScheduleReport:
    """Totals of adaptive domain schedules by label."""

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


def build_adaptive_domain_schedule_report(
    title: str,
    items: list[AdaptiveDomainSchedule],
    clock: Clock,
) -> AdaptiveDomainScheduleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return AdaptiveDomainScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_adaptive_domain_schedule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_adaptive_domain_schedule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-domain-schedule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
