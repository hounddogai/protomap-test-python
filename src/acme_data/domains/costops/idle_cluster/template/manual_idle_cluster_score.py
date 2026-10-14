"""Manual idle cluster scores: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualIdleClusterScoreStatus(StrEnum):
    """Where a manual idle cluster score is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ManualIdleClusterScore:
    """One manual idle cluster score, with what the planners need to act on it."""

    code: str
    name: str
    drift: float
    source: str
    checksum: str
    unit: str
    threshold: float
    timezone: str
    status: ManualIdleClusterScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualIdleClusterScoreStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ManualIdleClusterScoreStatus) -> bool:
        match self.status:
            case ManualIdleClusterScoreStatus.IDLE:
                return next_ == ManualIdleClusterScoreStatus.STOPPED
            case ManualIdleClusterScoreStatus.WARMING:
                match next_:
                    case ManualIdleClusterScoreStatus.READY:
                        return True
                return False
            case ManualIdleClusterScoreStatus.READY:
                match next_:
                    case ManualIdleClusterScoreStatus.DRAINING:
                        return True
                return False
            case ManualIdleClusterScoreStatus.DRAINING:
                return next_ == ManualIdleClusterScoreStatus.STOPPED
        return False

    def move_to(self, next_: ManualIdleClusterScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual idle cluster score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'manual idle cluster score'} {self.code}"

    def net_exposure(self) -> float:
        return round(self.threshold * self.drift, 2)

    def copy(self) -> ManualIdleClusterScore:
        return ManualIdleClusterScore(
            code=self.code,
            name=self.name,
            drift=self.drift,
            source=self.source,
            checksum=self.checksum,
            unit=self.unit,
            threshold=self.threshold,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_manual_idle_cluster_score(code: str, name: str) -> ManualIdleClusterScore:
    """Starts a manual idle cluster score in status idle."""
    return ManualIdleClusterScore(
        code=code,
        name=name,
        drift=0.0,
        source="",
        checksum="",
        unit="",
        threshold=0.0,
        timezone="",
        status=ManualIdleClusterScoreStatus.IDLE,
    )


class ManualIdleClusterScoreRule(Protocol):
    """A rule a manual idle cluster score must pass. Check returns its problems, or none."""

    def check(self, item: ManualIdleClusterScore) -> list[str]: ...


@dataclass
class ManualIdleClusterScoreRequiredCodeRule:
    message: str

    def check(self, item: ManualIdleClusterScore) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualIdleClusterScoreRequiredSourceRule:
    message: str

    def check(self, item: ManualIdleClusterScore) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualIdleClusterScoreSourceLengthRule:
    max_length: int

    def check(self, item: ManualIdleClusterScore) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualIdleClusterScoreCodeLengthRule:
    max_length: int

    def check(self, item: ManualIdleClusterScore) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualIdleClusterScoreAllowedChecksumRule:
    allowed: list[str]

    def check(self, item: ManualIdleClusterScore) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.checksum) in self.allowed:
            return [f"checksum {item.checksum} is not allowed"]
        return []


@dataclass
class ManualIdleClusterScoreValidator:
    """Runs every rule of a manual idle cluster score."""

    rules: list[ManualIdleClusterScoreRule]

    def validate(self, item: ManualIdleClusterScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualIdleClusterScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualIdleClusterScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_idle_cluster_score_validator() -> ManualIdleClusterScoreValidator:
    return ManualIdleClusterScoreValidator(
        rules=[ManualIdleClusterScoreRequiredCodeRule(message="manual idle cluster score needs an entry"), ManualIdleClusterScoreRequiredSourceRule(message="manual idle cluster score needs an entry"), ManualIdleClusterScoreSourceLengthRule(max_length=255), ManualIdleClusterScoreCodeLengthRule(max_length=255), ManualIdleClusterScoreAllowedChecksumRule(allowed=[])],
    )


class ManualIdleClusterScoreFactor(Protocol):
    """One step of the manual idle cluster score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualIdleClusterScore, value: float) -> float: ...


@dataclass
class MinimumManualIdleClusterScoreAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualIdleClusterScore, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredManualIdleClusterScoreAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualIdleClusterScore, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingManualIdleClusterScoreAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualIdleClusterScore, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SourceManualIdleClusterScoreAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: ManualIdleClusterScore, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ManualIdleClusterScoreThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: ManualIdleClusterScore, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class ManualIdleClusterScoreEngine:
    """Runs the manual idle cluster score steps in order and keeps a trace of each."""

    steps: list[ManualIdleClusterScoreFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ManualIdleClusterScore) -> float:
        current = item.net_exposure()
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

    def evaluate_all(self, items: list[ManualIdleClusterScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_manual_idle_cluster_score_engine() -> ManualIdleClusterScoreEngine:
    return ManualIdleClusterScoreEngine(
        steps=[MinimumManualIdleClusterScoreAdjuster(minimum=8.0), TieredManualIdleClusterScoreAdjuster(bounds=[443.0, 2386.0, 8326.0, 9689.0], rates=[0.98, 0.93, 1.06, 1.09]), RoundingManualIdleClusterScoreAdjuster(step=0.5), SourceManualIdleClusterScoreAdjuster(factors={"south": 1.15}), ManualIdleClusterScoreThresholdOffsetAdjuster(weight=1.12)],
        trace=[],
        floor=4.7,
        ceiling=9105.4,
    )


@dataclass
class ManualIdleClusterScoreView:
    """How screens and exports show a manual idle cluster score."""

    code: str
    name: str
    drift_text: str
    source: str
    checksum_text: str
    unit: str
    threshold_text: str
    timezone: str
    status_label: str


def to_manual_idle_cluster_score_view(item: ManualIdleClusterScore) -> ManualIdleClusterScoreView:
    return ManualIdleClusterScoreView(
        code=item.code,
        name=truncate(item.name, 40),
        drift_text=format(item.drift, ".2f"),
        source=item.source,
        checksum_text=item.checksum,
        unit=truncate(item.unit, 64),
        threshold_text=format(item.threshold, ".2f"),
        timezone=item.timezone,
        status_label=f"{item.status}".upper(),
    )


def to_manual_idle_cluster_score_views(items: list[ManualIdleClusterScore]) -> list[ManualIdleClusterScoreView]:
    views: list[ManualIdleClusterScoreView] = []
    for item in items:
        views.append(to_manual_idle_cluster_score_view(item))
    return views


def sum_manual_idle_cluster_score_view(view: ManualIdleClusterScoreView) -> float:
    parsed_drift = float(view.drift_text)
    parsed_threshold = float(view.threshold_text)
    return parsed_drift + parsed_threshold


@dataclass
class ManualIdleClusterScoreReport:
    """Totals of manual idle cluster scores by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_manual_idle_cluster_score_report(
    title: str,
    items: list[ManualIdleClusterScore],
    clock: Clock,
) -> ManualIdleClusterScoreReport:
    groups: dict[str, list[ManualIdleClusterScore]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ManualIdleClusterScore] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_exposure()), 2)
        counts[key] = len(members)
    return ManualIdleClusterScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_manual_idle_cluster_score_code(code: str) -> str:
    """Puts a manual idle cluster score code in its canonical MICS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MICS-"):
        return clean
    return f"MICS-{clean.replace(' ', '-')}"


def manual_idle_cluster_score_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
