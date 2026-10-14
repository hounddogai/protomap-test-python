"""Global replay manifests: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlobalReplayManifestStatus(StrEnum):
    """Where a global replay manifest is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class GlobalReplayManifest:
    """One global replay manifest, with what the planners need to act on it."""

    code: str
    name: str
    visible: bool
    margin: float
    timezone: str
    starts_at: int
    partition: str
    status: GlobalReplayManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalReplayManifestStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalReplayManifestStatus) -> bool:
        match self.status:
            case GlobalReplayManifestStatus.CREATED:
                match next_:
                    case GlobalReplayManifestStatus.VALIDATED | GlobalReplayManifestStatus.RETIRED:
                        return True
                return False
            case GlobalReplayManifestStatus.VALIDATED:
                return next_ == GlobalReplayManifestStatus.PUBLISHED or next_ == GlobalReplayManifestStatus.RETIRED
            case GlobalReplayManifestStatus.PUBLISHED:
                return next_ == GlobalReplayManifestStatus.RETIRED
        return False

    def move_to(self, next_: GlobalReplayManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global replay manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_value(self) -> float:
        return round(float(self.starts_at) - self.margin, 2)

    def copy(self) -> GlobalReplayManifest:
        return GlobalReplayManifest(
            code=self.code,
            name=self.name,
            visible=self.visible,
            margin=self.margin,
            timezone=self.timezone,
            starts_at=self.starts_at,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_global_replay_manifest(code: str, name: str) -> GlobalReplayManifest:
    """Starts a global replay manifest in status created."""
    return GlobalReplayManifest(
        code=code,
        name=name,
        visible=False,
        margin=0.0,
        timezone="",
        starts_at=0,
        partition="",
        status=GlobalReplayManifestStatus.CREATED,
    )


class GlobalReplayManifestRule(Protocol):
    """A rule a global replay manifest must pass. Check returns its problems, or none."""

    def check(self, item: GlobalReplayManifest) -> list[str]: ...


@dataclass
class GlobalReplayManifestTimezoneLengthRule:
    max_length: int

    def check(self, item: GlobalReplayManifest) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalReplayManifestMarginRangeRule:
    min: float
    max: float

    def check(self, item: GlobalReplayManifest) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalReplayManifestRequiredTimezoneRule:
    message: str

    def check(self, item: GlobalReplayManifest) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalReplayManifestRequiredPartitionRule:
    message: str

    def check(self, item: GlobalReplayManifest) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalReplayManifestValidator:
    """Runs every rule of a global replay manifest."""

    rules: list[GlobalReplayManifestRule]

    def validate(self, item: GlobalReplayManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalReplayManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalReplayManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_replay_manifest_validator() -> GlobalReplayManifestValidator:
    return GlobalReplayManifestValidator(
        rules=[GlobalReplayManifestTimezoneLengthRule(max_length=32), GlobalReplayManifestMarginRangeRule(min=5.9, max=4145.3), GlobalReplayManifestRequiredTimezoneRule(message="global replay manifest needs an entry"), GlobalReplayManifestRequiredPartitionRule(message="global replay manifest needs an entry")],
    )


class GlobalReplayManifestModifier(Protocol):
    """One step of the global replay manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalReplayManifest, value: float) -> float: ...


@dataclass
class CapGlobalReplayManifestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalReplayManifest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentGlobalReplayManifestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalReplayManifest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredGlobalReplayManifestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalReplayManifest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class GlobalReplayManifestEngine:
    """Runs the global replay manifest steps in order and keeps a trace of each."""

    steps: list[GlobalReplayManifestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GlobalReplayManifest) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalReplayManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_global_replay_manifest_engine() -> GlobalReplayManifestEngine:
    return GlobalReplayManifestEngine(
        steps=[CapGlobalReplayManifestAdjuster(cap=20791.0), PercentGlobalReplayManifestAdjuster(percent=18.5), TieredGlobalReplayManifestAdjuster(bounds=[2461.0, 3957.0, 5381.0, 7144.0], rates=[1.12, 0.86, 1.19, 1.16])],
        trace=[],
        floor=4.4,
        ceiling=39739.9,
    )


@dataclass
class GlobalReplayManifestView:
    """How screens and exports show a global replay manifest."""

    code_text: str
    name: str
    visible: str
    margin_text: str
    timezone: str
    starts_at_text: str
    partition: str
    status_label: str


def to_global_replay_manifest_view(item: GlobalReplayManifest) -> GlobalReplayManifestView:
    return GlobalReplayManifestView(
        code_text=item.code,
        name=item.name,
        visible=f"{item.visible}",
        margin_text=format(item.margin, ".2f"),
        timezone=item.timezone,
        starts_at_text=str(item.starts_at),
        partition=truncate(item.partition, 80),
        status_label=f"{item.status}".upper(),
    )


def to_global_replay_manifest_views(items: list[GlobalReplayManifest]) -> list[GlobalReplayManifestView]:
    views: list[GlobalReplayManifestView] = []
    for item in items:
        views.append(to_global_replay_manifest_view(item))
    return views


def sum_global_replay_manifest_view(view: GlobalReplayManifestView) -> float:
    parsed_margin = float(view.margin_text)
    parsed_starts_at = int(view.starts_at_text)
    return parsed_margin + float(parsed_starts_at)


@dataclass
class GlobalReplayManifestReport:
    """Totals of global replay manifests by name."""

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


def build_global_replay_manifest_report(
    title: str,
    items: list[GlobalReplayManifest],
    clock: Clock,
) -> GlobalReplayManifestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return GlobalReplayManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_global_replay_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-replay-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_global_replay_manifest_code(code: str) -> str:
    """Puts a global replay manifest code in its canonical GRM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GRM-"):
        return clean
    return f"GRM-{clean.replace(' ', '-')}"


def global_replay_manifest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.5
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
