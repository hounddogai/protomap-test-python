"""Storage tier digests: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.text import normalize


class StorageTierDigestStatus(StrEnum):
    """Where a storage tier digest is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class StorageTierDigest:
    """One storage tier digest, with what the planners need to act on it."""

    code: str
    name: str
    version: int
    title: str
    amount: float
    freshness_hours: int
    quantity: int
    model_id: str
    window_days: int
    ceiling: float
    margin: float
    status: StorageTierDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StorageTierDigestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: StorageTierDigestStatus) -> bool:
        match self.status:
            case StorageTierDigestStatus.PLANNED:
                return next_ == StorageTierDigestStatus.IN_PROGRESS
            case StorageTierDigestStatus.SCHEDULED:
                return next_ == StorageTierDigestStatus.IN_PROGRESS or next_ == StorageTierDigestStatus.CANCELLED
            case StorageTierDigestStatus.IN_PROGRESS:
                match next_:
                    case StorageTierDigestStatus.COMPLETED:
                        return True
                return False
            case StorageTierDigestStatus.COMPLETED:
                return next_ == StorageTierDigestStatus.CANCELLED
        return False

    def move_to(self, next_: StorageTierDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"storage tier digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_total(self) -> float:
        return round(float(self.version) + float(self.window_days), 2)

    def copy(self) -> StorageTierDigest:
        return StorageTierDigest(
            code=self.code,
            name=self.name,
            version=self.version,
            title=self.title,
            amount=self.amount,
            freshness_hours=self.freshness_hours,
            quantity=self.quantity,
            model_id=self.model_id,
            window_days=self.window_days,
            ceiling=self.ceiling,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_storage_tier_digest(code: str, name: str) -> StorageTierDigest:
    """Starts a storage tier digest in status planned."""
    return StorageTierDigest(
        code=code,
        name=name,
        version=0,
        title="",
        amount=0.0,
        freshness_hours=0,
        quantity=0,
        model_id="",
        window_days=0,
        ceiling=0.0,
        margin=0.0,
        status=StorageTierDigestStatus.PLANNED,
    )


class StorageTierDigestRule(Protocol):
    """A rule a storage tier digest must pass. Check returns its problems, or none."""

    def check(self, item: StorageTierDigest) -> list[str]: ...


@dataclass
class StorageTierDigestCodePrefixRule:
    prefix: str

    def check(self, item: StorageTierDigest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StorageTierDigestQuantityRangeRule:
    min: int
    max: int

    def check(self, item: StorageTierDigest) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class StorageTierDigestRequiredTitleRule:
    message: str

    def check(self, item: StorageTierDigest) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class StorageTierDigestValidator:
    """Runs every rule of a storage tier digest."""

    rules: list[StorageTierDigestRule]

    def validate(self, item: StorageTierDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StorageTierDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StorageTierDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_storage_tier_digest_validator() -> StorageTierDigestValidator:
    return StorageTierDigestValidator(
        rules=[StorageTierDigestCodePrefixRule(prefix="OPS"), StorageTierDigestQuantityRangeRule(min=80, max=3600), StorageTierDigestRequiredTitleRule(message="storage tier digest needs a value")],
    )


class StorageTierDigestStep(Protocol):
    """One step of the storage tier digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StorageTierDigest, value: float) -> float: ...


@dataclass
class TieredStorageTierDigestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StorageTierDigest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapStorageTierDigestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StorageTierDigest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentStorageTierDigestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StorageTierDigest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StorageTierDigestFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: StorageTierDigest, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class StorageTierDigestEngine:
    """Runs the storage tier digest steps in order and keeps a trace of each."""

    steps: list[StorageTierDigestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: StorageTierDigest) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[StorageTierDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_storage_tier_digest_engine() -> StorageTierDigestEngine:
    return StorageTierDigestEngine(
        steps=[TieredStorageTierDigestAdjuster(bounds=[4118.0, 4683.0, 5279.0, 9460.0], rates=[1.01, 1.05, 1.18, 1.19]), CapStorageTierDigestAdjuster(cap=18766.0), PercentStorageTierDigestAdjuster(percent=-10.2), StorageTierDigestFreshnessHoursOffsetAdjuster(weight=1.7)],
        trace=[],
        floor=0.5,
        ceiling=19470.8,
    )


def storage_tier_digest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def merge_storage_tier_digest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
