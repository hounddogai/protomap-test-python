"""Tiered audit manifests: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class TieredAuditManifestStatus(StrEnum):
    """Where a tiered audit manifest is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class TieredAuditManifest:
    """A tiered audit manifest as the audit team keeps it."""

    code: str
    label: str
    title: str
    archived: bool
    segment: str
    rate: float
    starts_at: int
    minimum: float
    status: TieredAuditManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredAuditManifestStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: TieredAuditManifestStatus) -> bool:
        match self.status:
            case TieredAuditManifestStatus.NEW:
                return next_ == TieredAuditManifestStatus.DONE
            case TieredAuditManifestStatus.QUEUED:
                match next_:
                    case TieredAuditManifestStatus.DONE | TieredAuditManifestStatus.FAILED:
                        return True
                return False
            case TieredAuditManifestStatus.RUNNING:
                match next_:
                    case TieredAuditManifestStatus.DONE | TieredAuditManifestStatus.FAILED:
                        return True
                return False
            case TieredAuditManifestStatus.DONE:
                return next_ == TieredAuditManifestStatus.FAILED
        return False

    def move_to(self, next_: TieredAuditManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered audit manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_exposure(self) -> float:
        return round(self.minimum * self.rate, 2)

    def copy(self) -> TieredAuditManifest:
        return TieredAuditManifest(
            code=self.code,
            label=self.label,
            title=self.title,
            archived=self.archived,
            segment=self.segment,
            rate=self.rate,
            starts_at=self.starts_at,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_tiered_audit_manifest(code: str, label: str) -> TieredAuditManifest:
    """Starts a tiered audit manifest in status new."""
    return TieredAuditManifest(
        code=code,
        label=label,
        title="",
        archived=False,
        segment="",
        rate=0.0,
        starts_at=0,
        minimum=0.0,
        status=TieredAuditManifestStatus.NEW,
    )


class TieredAuditManifestRule(Protocol):
    """A rule a tiered audit manifest must pass. Check returns its problems, or none."""

    def check(self, item: TieredAuditManifest) -> list[str]: ...


@dataclass
class TieredAuditManifestRequiredTitleRule:
    message: str

    def check(self, item: TieredAuditManifest) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredAuditManifestRequiredCodeRule:
    message: str

    def check(self, item: TieredAuditManifest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredAuditManifestSegmentLengthRule:
    max_length: int

    def check(self, item: TieredAuditManifest) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredAuditManifestRequiredLabelRule:
    message: str

    def check(self, item: TieredAuditManifest) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredAuditManifestValidator:
    """Runs every rule of a tiered audit manifest."""

    rules: list[TieredAuditManifestRule]

    def validate(self, item: TieredAuditManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredAuditManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredAuditManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_audit_manifest_validator() -> TieredAuditManifestValidator:
    return TieredAuditManifestValidator(
        rules=[TieredAuditManifestRequiredTitleRule(message="tiered audit manifest needs an entry"), TieredAuditManifestRequiredCodeRule(message="tiered audit manifest needs an entry"), TieredAuditManifestSegmentLengthRule(max_length=64), TieredAuditManifestRequiredLabelRule(message="tiered audit manifest needs a value")],
    )


class TieredAuditManifestStep(Protocol):
    """One step of the tiered audit manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredAuditManifest, value: float) -> float: ...


@dataclass
class SegmentTieredAuditManifestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: TieredAuditManifest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredAuditManifestRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: TieredAuditManifest, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class RoundingTieredAuditManifestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredAuditManifest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapTieredAuditManifestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredAuditManifest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentTieredAuditManifestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredAuditManifest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredTieredAuditManifestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredAuditManifest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TieredAuditManifestEngine:
    """Runs the tiered audit manifest steps in order and keeps a trace of each."""

    steps: list[TieredAuditManifestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TieredAuditManifest) -> float:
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

    def evaluate_all(self, items: list[TieredAuditManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_tiered_audit_manifest_engine() -> TieredAuditManifestEngine:
    return TieredAuditManifestEngine(
        steps=[SegmentTieredAuditManifestAdjuster(factors={"east": 1.01, "west": 1.38}), TieredAuditManifestRateOffsetAdjuster(weight=0.75), RoundingTieredAuditManifestAdjuster(step=0.5), CapTieredAuditManifestAdjuster(cap=16931.0), PercentTieredAuditManifestAdjuster(percent=19.5), TieredTieredAuditManifestAdjuster(bounds=[3387.0, 3983.0, 6884.0, 9504.0], rates=[0.9, 0.84, 1.17, 1.13])],
        trace=[],
        floor=4.1,
        ceiling=92679.2,
    )


@dataclass
class TieredAuditManifestView:
    """How screens and exports show a tiered audit manifest."""

    code: str
    label_text: str
    title: str
    archived_text: str
    segment_text: str
    rate: str
    starts_at: str
    minimum: str
    status_label: str


def to_tiered_audit_manifest_view(item: TieredAuditManifest) -> TieredAuditManifestView:
    return TieredAuditManifestView(
        code=item.code,
        label_text=item.label,
        title=truncate(item.title, 80),
        archived_text=f"{item.archived}",
        segment_text=item.segment,
        rate=format(item.rate, ".2f"),
        starts_at=str(item.starts_at),
        minimum=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_audit_manifest_views(items: list[TieredAuditManifest]) -> list[TieredAuditManifestView]:
    views: list[TieredAuditManifestView] = []
    for item in items:
        views.append(to_tiered_audit_manifest_view(item))
    return views


def sum_tiered_audit_manifest_view(view: TieredAuditManifestView) -> float:
    parsed_rate = float(view.rate)
    parsed_starts_at = int(view.starts_at)
    parsed_minimum = float(view.minimum)
    return parsed_rate + float(parsed_starts_at) + parsed_minimum


def tiered_audit_manifest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def probe_tiered_audit_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-audit-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def tiered_audit_manifest_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def tiered_audit_manifest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.06
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
