"""Storage tier exceptions: the record, its calculation, views, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.storage_tier.template.storage_tier_template import (
    StorageTierTemplate,
    storage_tier_template_bucket,
)
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class StorageTierExceptionStatus(StrEnum):
    """Where a storage tier exception is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class StorageTierException:
    """One storage tier exception, with what the planners need to act on it."""

    code: str
    label: str
    timezone: str
    notes: str
    name: str
    null_ratio: float
    external_ref: str
    window_days: int
    pinned: bool
    partition: str
    status: StorageTierExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StorageTierExceptionStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: StorageTierExceptionStatus) -> bool:
        match self.status:
            case StorageTierExceptionStatus.NEW:
                match next_:
                    case StorageTierExceptionStatus.QUEUED | StorageTierExceptionStatus.RUNNING:
                        return True
                return False
            case StorageTierExceptionStatus.QUEUED:
                return next_ == StorageTierExceptionStatus.DONE
            case StorageTierExceptionStatus.RUNNING:
                match next_:
                    case StorageTierExceptionStatus.DONE | StorageTierExceptionStatus.FAILED:
                        return True
                return False
            case StorageTierExceptionStatus.DONE:
                return next_ == StorageTierExceptionStatus.FAILED
        return False

    def move_to(self, next_: StorageTierExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"storage tier exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'storage tier exception'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(self.null_ratio * float(self.window_days), 2)

    def copy(self) -> StorageTierException:
        return StorageTierException(
            code=self.code,
            label=self.label,
            timezone=self.timezone,
            notes=self.notes,
            name=self.name,
            null_ratio=self.null_ratio,
            external_ref=self.external_ref,
            window_days=self.window_days,
            pinned=self.pinned,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_storage_tier_exception(code: str, label: str) -> StorageTierException:
    """Starts a storage tier exception in status new."""
    return StorageTierException(
        code=code,
        label=label,
        timezone="",
        notes="",
        name="",
        null_ratio=0.0,
        external_ref="",
        window_days=0,
        pinned=False,
        partition="",
        status=StorageTierExceptionStatus.NEW,
    )


class StorageTierExceptionFactor(Protocol):
    """One step of the storage tier exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StorageTierException, value: float) -> float: ...


@dataclass
class MinimumStorageTierExceptionAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StorageTierException, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LabelStorageTierExceptionAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: StorageTierException, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentStorageTierExceptionAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StorageTierException, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingStorageTierExceptionAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StorageTierException, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredStorageTierExceptionAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StorageTierException, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class StorageTierExceptionEngine:
    """Runs the storage tier exception steps in order and keeps a trace of each."""

    steps: list[StorageTierExceptionFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: StorageTierException) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StorageTierException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_storage_tier_exception_engine() -> StorageTierExceptionEngine:
    return StorageTierExceptionEngine(
        steps=[MinimumStorageTierExceptionAdjuster(minimum=44.2), LabelStorageTierExceptionAdjuster(factors={"online": 1.23}), PercentStorageTierExceptionAdjuster(percent=22.6), RoundingStorageTierExceptionAdjuster(step=5.0), TieredStorageTierExceptionAdjuster(bounds=[892.0, 6415.0, 8037.0], rates=[1.07, 1.09, 1.03])],
        trace=[],
        floor=2.4,
        ceiling=95399.2,
    )


@dataclass
class StorageTierExceptionView:
    """How screens and exports show a storage tier exception."""

    code: str
    label_text: str
    timezone_text: str
    notes: str
    name_text: str
    null_ratio_text: str
    external_ref: str
    window_days: str
    pinned_text: str
    partition: str
    status_label: str


def to_storage_tier_exception_view(item: StorageTierException) -> StorageTierExceptionView:
    return StorageTierExceptionView(
        code=item.code,
        label_text=truncate(item.label, 40),
        timezone_text=item.timezone,
        notes=item.notes,
        name_text=item.name,
        null_ratio_text=format(item.null_ratio, ".2f"),
        external_ref=item.external_ref,
        window_days=str(item.window_days),
        pinned_text=f"{item.pinned}",
        partition=item.partition,
        status_label=f"{item.status}".upper(),
    )


def to_storage_tier_exception_views(items: list[StorageTierException]) -> list[StorageTierExceptionView]:
    views: list[StorageTierExceptionView] = []
    for item in items:
        views.append(to_storage_tier_exception_view(item))
    return views


def sum_storage_tier_exception_view(view: StorageTierExceptionView) -> float:
    parsed_null_ratio = float(view.null_ratio_text)
    parsed_window_days = int(view.window_days)
    return parsed_null_ratio + float(parsed_window_days)


def normalize_storage_tier_exception_code(code: str) -> str:
    """Puts a storage tier exception code in its canonical STE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("STE-"):
        return clean
    return f"STE-{clean.replace(' ', '-')}"


def classify_storage_tier_exception(score: float) -> str:
    """Names the band a storage tier exception score falls in."""
    if score < 9.1:
        return "watch"
    if score < 9.1:
        return "low"
    if score < 21.3:
        return "medium"
    if score < 62.6:
        return "critical"
    return "minimal"


def storage_tier_exception_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 43518.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 43518.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_storage_tier_templates_for_exception(items: list[StorageTierTemplate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_storage_tier_exceptions_from_template(items: list[StorageTierTemplate]) -> list[StorageTierException]:
    out: list[StorageTierException] = []
    for item in items:
        derived = new_storage_tier_exception(item.code + "-copy", item.label())
        out.append(derived)
    return out


def merge_storage_tier_exception(item: StorageTierException) -> str:
    return storage_tier_template_bucket(item.adjusted_exposure())
