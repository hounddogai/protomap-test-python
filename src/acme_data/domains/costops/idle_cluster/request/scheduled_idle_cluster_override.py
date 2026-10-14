"""Scheduled idle cluster overrides: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledIdleClusterOverrideStatus(StrEnum):
    """Where a scheduled idle cluster override is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ScheduledIdleClusterOverride:
    """A scheduled idle cluster override. Its code is unique within a tenant."""

    code: str
    title: str
    weight: float
    active: bool
    external_ref: str
    locale: str
    status: ScheduledIdleClusterOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledIdleClusterOverrideStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ScheduledIdleClusterOverrideStatus) -> bool:
        match self.status:
            case ScheduledIdleClusterOverrideStatus.OPEN:
                match next_:
                    case ScheduledIdleClusterOverrideStatus.ARCHIVED:
                        return True
                return False
            case ScheduledIdleClusterOverrideStatus.IN_REVIEW:
                return next_ == ScheduledIdleClusterOverrideStatus.REOPENED or next_ == ScheduledIdleClusterOverrideStatus.ARCHIVED
            case ScheduledIdleClusterOverrideStatus.RESOLVED:
                return next_ == ScheduledIdleClusterOverrideStatus.REOPENED or next_ == ScheduledIdleClusterOverrideStatus.ARCHIVED
            case ScheduledIdleClusterOverrideStatus.REOPENED:
                return next_ == ScheduledIdleClusterOverrideStatus.ARCHIVED
        return False

    def move_to(self, next_: ScheduledIdleClusterOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled idle cluster override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'scheduled idle cluster override'} {self.code}"

    def measured_value(self) -> float:
        return self.weight

    def copy(self) -> ScheduledIdleClusterOverride:
        return ScheduledIdleClusterOverride(
            code=self.code,
            title=self.title,
            weight=self.weight,
            active=self.active,
            external_ref=self.external_ref,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_scheduled_idle_cluster_override(code: str, title: str) -> ScheduledIdleClusterOverride:
    """Starts a scheduled idle cluster override in status open."""
    return ScheduledIdleClusterOverride(
        code=code,
        title=title,
        weight=0.0,
        active=False,
        external_ref="",
        locale="",
        status=ScheduledIdleClusterOverrideStatus.OPEN,
    )


class ScheduledIdleClusterOverrideRule(Protocol):
    """A rule a scheduled idle cluster override must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledIdleClusterOverride) -> list[str]: ...


@dataclass
class ScheduledIdleClusterOverrideCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledIdleClusterOverride) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledIdleClusterOverrideLocaleLengthRule:
    max_length: int

    def check(self, item: ScheduledIdleClusterOverride) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledIdleClusterOverrideActiveGuardRule:
    limit: float

    def check(self, item: ScheduledIdleClusterOverride) -> list[str]:
        if item.active and item.weight > self.limit:
            return [f"weight {item.weight} exceeds {self.limit} while active"]
        return []


@dataclass
class ScheduledIdleClusterOverrideValidator:
    """Runs every rule of a scheduled idle cluster override."""

    rules: list[ScheduledIdleClusterOverrideRule]

    def validate(self, item: ScheduledIdleClusterOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledIdleClusterOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledIdleClusterOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_idle_cluster_override_validator() -> ScheduledIdleClusterOverrideValidator:
    return ScheduledIdleClusterOverrideValidator(
        rules=[ScheduledIdleClusterOverrideCodePrefixRule(prefix="ACM"), ScheduledIdleClusterOverrideLocaleLengthRule(max_length=32), ScheduledIdleClusterOverrideActiveGuardRule(limit=3.8)],
    )


class ScheduledIdleClusterOverrideAdjuster(Protocol):
    """One step of the scheduled idle cluster override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledIdleClusterOverride, value: float) -> float: ...


@dataclass
class LocaleScheduledIdleClusterOverrideAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: ScheduledIdleClusterOverride, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentScheduledIdleClusterOverrideAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledIdleClusterOverride, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapScheduledIdleClusterOverrideAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledIdleClusterOverride, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedScheduledIdleClusterOverrideAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledIdleClusterOverride, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredScheduledIdleClusterOverrideAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledIdleClusterOverride, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ScheduledIdleClusterOverrideEngine:
    """Runs the scheduled idle cluster override steps in order and keeps a trace of each."""

    steps: list[ScheduledIdleClusterOverrideAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ScheduledIdleClusterOverride) -> float:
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

    def evaluate_all(self, items: list[ScheduledIdleClusterOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_scheduled_idle_cluster_override_engine(flags: Registry) -> ScheduledIdleClusterOverrideEngine:
    return ScheduledIdleClusterOverrideEngine(
        steps=[LocaleScheduledIdleClusterOverrideAdjuster(factors={"west": 0.95}), PercentScheduledIdleClusterOverrideAdjuster(percent=17.4), CapScheduledIdleClusterOverrideAdjuster(cap=10745.0), FlaggedScheduledIdleClusterOverrideAdjuster(flags=flags, flag="scheduled-idle-cluster-override-global", percent=-0.9), TieredScheduledIdleClusterOverrideAdjuster(bounds=[1634.0, 5245.0, 6359.0, 6524.0], rates=[1.08, 1.03, 0.93, 0.86])],
        trace=[],
        floor=4.7,
        ceiling=76150.6,
    )


@dataclass
class ScheduledIdleClusterOverrideView:
    """How screens and exports show a scheduled idle cluster override."""

    code: str
    title: str
    weight: str
    active: str
    external_ref: str
    locale: str
    status_label: str


def to_scheduled_idle_cluster_override_view(item: ScheduledIdleClusterOverride) -> ScheduledIdleClusterOverrideView:
    return ScheduledIdleClusterOverrideView(
        code=item.code,
        title=item.title,
        weight=format(item.weight, ".2f"),
        active=f"{item.active}",
        external_ref=item.external_ref,
        locale=item.locale,
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_idle_cluster_override_views(
    items: list[ScheduledIdleClusterOverride],
) -> list[ScheduledIdleClusterOverrideView]:
    views: list[ScheduledIdleClusterOverrideView] = []
    for item in items:
        views.append(to_scheduled_idle_cluster_override_view(item))
    return views


def sum_scheduled_idle_cluster_override_view(view: ScheduledIdleClusterOverrideView) -> float:
    parsed_weight = float(view.weight)
    return parsed_weight


@dataclass
class ScheduledIdleClusterOverrideReport:
    """Totals of scheduled idle cluster overrides by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_scheduled_idle_cluster_override_report(
    title: str,
    items: list[ScheduledIdleClusterOverride],
    clock: Clock,
) -> ScheduledIdleClusterOverrideReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledIdleClusterOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_scheduled_idle_cluster_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-idle-cluster-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_scheduled_idle_cluster_override_code(code: str) -> str:
    """Puts a scheduled idle cluster override code in its canonical SICO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SICO-"):
        return clean
    return f"SICO-{clean.replace(' ', '-')}"
