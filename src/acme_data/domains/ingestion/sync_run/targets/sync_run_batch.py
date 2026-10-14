"""Sync run batches: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class SyncRunBatchStatus(StrEnum):
    """Where a sync run batch is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class SyncRunBatch:
    """A sync run batch. Its code is unique within a tenant."""

    code: str
    label: str
    phone: str
    threshold: float
    owner_team: str
    country: str
    status: SyncRunBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SyncRunBatchStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: SyncRunBatchStatus) -> bool:
        match self.status:
            case SyncRunBatchStatus.IDLE:
                match next_:
                    case SyncRunBatchStatus.STOPPED:
                        return True
                return False
            case SyncRunBatchStatus.WARMING:
                return next_ == SyncRunBatchStatus.READY or next_ == SyncRunBatchStatus.DRAINING
            case SyncRunBatchStatus.READY:
                match next_:
                    case SyncRunBatchStatus.DRAINING | SyncRunBatchStatus.STOPPED:
                        return True
                return False
            case SyncRunBatchStatus.DRAINING:
                match next_:
                    case SyncRunBatchStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: SyncRunBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"sync run batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def measured_value(self) -> float:
        return self.threshold

    def copy(self) -> SyncRunBatch:
        return SyncRunBatch(
            code=self.code,
            label=self.label,
            phone=self.phone,
            threshold=self.threshold,
            owner_team=self.owner_team,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_sync_run_batch(code: str, label: str) -> SyncRunBatch:
    """Starts a sync run batch in status idle."""
    return SyncRunBatch(
        code=code,
        label=label,
        phone="",
        threshold=0.0,
        owner_team="",
        country="",
        status=SyncRunBatchStatus.IDLE,
    )


class SyncRunBatchRule(Protocol):
    """A rule a sync run batch must pass. Check returns its problems, or none."""

    def check(self, item: SyncRunBatch) -> list[str]: ...


@dataclass
class SyncRunBatchRequiredPhoneRule:
    message: str

    def check(self, item: SyncRunBatch) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class SyncRunBatchCodePrefixRule:
    prefix: str

    def check(self, item: SyncRunBatch) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SyncRunBatchRequiredOwnerTeamRule:
    message: str

    def check(self, item: SyncRunBatch) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class SyncRunBatchAllowedCountryRule:
    allowed: list[str]

    def check(self, item: SyncRunBatch) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.country) in self.allowed:
            return [f"country {item.country} is above maximum"]
        return []


@dataclass
class SyncRunBatchValidator:
    """Runs every rule of a sync run batch."""

    rules: list[SyncRunBatchRule]

    def validate(self, item: SyncRunBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SyncRunBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SyncRunBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_sync_run_batch_validator() -> SyncRunBatchValidator:
    return SyncRunBatchValidator(
        rules=[SyncRunBatchRequiredPhoneRule(message="sync run batch needs an entry"), SyncRunBatchCodePrefixRule(prefix="REF"), SyncRunBatchRequiredOwnerTeamRule(message="sync run batch needs this field"), SyncRunBatchAllowedCountryRule(allowed=[])],
    )


class SyncRunBatchFactor(Protocol):
    """One step of the sync run batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SyncRunBatch, value: float) -> float: ...


@dataclass
class MinimumSyncRunBatchAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SyncRunBatch, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredSyncRunBatchAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SyncRunBatch, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedSyncRunBatchAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SyncRunBatch, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingSyncRunBatchAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SyncRunBatch, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SyncRunBatchEngine:
    """Runs the sync run batch steps in order and keeps a trace of each."""

    steps: list[SyncRunBatchFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SyncRunBatch) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SyncRunBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_sync_run_batch_engine(flags: Registry) -> SyncRunBatchEngine:
    return SyncRunBatchEngine(
        steps=[MinimumSyncRunBatchAdjuster(minimum=2.4), TieredSyncRunBatchAdjuster(bounds=[1782.0, 3993.0], rates=[0.97, 0.83]), FlaggedSyncRunBatchAdjuster(flags=flags, flag="sync-run-batch-fallback", percent=-5.6), RoundingSyncRunBatchAdjuster(step=0.5)],
        trace=[],
        floor=3.5,
        ceiling=89064.0,
    )


@dataclass
class SyncRunBatchView:
    """How screens and exports show a sync run batch."""

    code: str
    label_text: str
    phone: str
    threshold_text: str
    owner_team: str
    country_text: str
    status_label: str


def to_sync_run_batch_view(item: SyncRunBatch) -> SyncRunBatchView:
    return SyncRunBatchView(
        code=item.code,
        label_text=truncate(item.label, 120),
        phone=item.phone,
        threshold_text=format(item.threshold, ".2f"),
        owner_team=item.owner_team,
        country_text=item.country,
        status_label=f"{item.status}".upper(),
    )


def to_sync_run_batch_views(items: list[SyncRunBatch]) -> list[SyncRunBatchView]:
    views: list[SyncRunBatchView] = []
    for item in items:
        views.append(to_sync_run_batch_view(item))
    return views


def sum_sync_run_batch_view(view: SyncRunBatchView) -> float:
    parsed_threshold = float(view.threshold_text)
    return parsed_threshold


def sync_run_batch_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def sync_run_batch_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.43
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_sync_run_batch_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
