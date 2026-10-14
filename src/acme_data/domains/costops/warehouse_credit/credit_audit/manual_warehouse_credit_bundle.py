"""Manual warehouse credit bundles: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.text import normalize, truncate


class ManualWarehouseCreditBundleStatus(StrEnum):
    """Where a manual warehouse credit bundle is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ManualWarehouseCreditBundle:
    """A manual warehouse credit bundle as the warehouse credit team keeps it."""

    code: str
    name: str
    dataset_id: str
    threshold: float
    sample_rate: float
    label: str
    partition: str
    notes: str
    title: str
    summary: str
    pinned: bool
    status: ManualWarehouseCreditBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualWarehouseCreditBundleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ManualWarehouseCreditBundleStatus) -> bool:
        match self.status:
            case ManualWarehouseCreditBundleStatus.PLANNED:
                match next_:
                    case ManualWarehouseCreditBundleStatus.IN_PROGRESS | ManualWarehouseCreditBundleStatus.COMPLETED:
                        return True
                return False
            case ManualWarehouseCreditBundleStatus.SCHEDULED:
                return next_ == ManualWarehouseCreditBundleStatus.COMPLETED
            case ManualWarehouseCreditBundleStatus.IN_PROGRESS:
                match next_:
                    case ManualWarehouseCreditBundleStatus.COMPLETED | ManualWarehouseCreditBundleStatus.CANCELLED:
                        return True
                return False
            case ManualWarehouseCreditBundleStatus.COMPLETED:
                return next_ == ManualWarehouseCreditBundleStatus.CANCELLED
        return False

    def move_to(self, next_: ManualWarehouseCreditBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual warehouse credit bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.name}]"

    def weighted_volume(self) -> float:
        return round(self.threshold * self.sample_rate, 2)

    def copy(self) -> ManualWarehouseCreditBundle:
        return ManualWarehouseCreditBundle(
            code=self.code,
            name=self.name,
            dataset_id=self.dataset_id,
            threshold=self.threshold,
            sample_rate=self.sample_rate,
            label=self.label,
            partition=self.partition,
            notes=self.notes,
            title=self.title,
            summary=self.summary,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_manual_warehouse_credit_bundle(code: str, name: str) -> ManualWarehouseCreditBundle:
    """Starts a manual warehouse credit bundle in status planned."""
    return ManualWarehouseCreditBundle(
        code=code,
        name=name,
        dataset_id="",
        threshold=0.0,
        sample_rate=0.0,
        label="",
        partition="",
        notes="",
        title="",
        summary="",
        pinned=False,
        status=ManualWarehouseCreditBundleStatus.PLANNED,
    )


class ManualWarehouseCreditBundleRule(Protocol):
    """A rule a manual warehouse credit bundle must pass. Check returns its problems, or none."""

    def check(self, item: ManualWarehouseCreditBundle) -> list[str]: ...


@dataclass
class ManualWarehouseCreditBundleRequiredNameRule:
    message: str

    def check(self, item: ManualWarehouseCreditBundle) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualWarehouseCreditBundleNameLengthRule:
    max_length: int

    def check(self, item: ManualWarehouseCreditBundle) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualWarehouseCreditBundlePinnedGuardRule:
    limit: float

    def check(self, item: ManualWarehouseCreditBundle) -> list[str]:
        if item.pinned and item.threshold > self.limit:
            return [f"threshold {item.threshold} exceeds {self.limit} while pinned"]
        return []


@dataclass
class ManualWarehouseCreditBundleValidator:
    """Runs every rule of a manual warehouse credit bundle."""

    rules: list[ManualWarehouseCreditBundleRule]

    def validate(self, item: ManualWarehouseCreditBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualWarehouseCreditBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualWarehouseCreditBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_warehouse_credit_bundle_validator() -> ManualWarehouseCreditBundleValidator:
    return ManualWarehouseCreditBundleValidator(
        rules=[ManualWarehouseCreditBundleRequiredNameRule(message="manual warehouse credit bundle needs a value"), ManualWarehouseCreditBundleNameLengthRule(max_length=3600), ManualWarehouseCreditBundlePinnedGuardRule(limit=6.4)],
    )


class ManualWarehouseCreditBundleModifier(Protocol):
    """One step of the manual warehouse credit bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualWarehouseCreditBundle, value: float) -> float: ...


@dataclass
class CapManualWarehouseCreditBundleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualWarehouseCreditBundle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentManualWarehouseCreditBundleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualWarehouseCreditBundle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumManualWarehouseCreditBundleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualWarehouseCreditBundle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ManualWarehouseCreditBundleEngine:
    """Runs the manual warehouse credit bundle steps in order and keeps a trace of each."""

    steps: list[ManualWarehouseCreditBundleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ManualWarehouseCreditBundle) -> float:
        current = item.weighted_volume()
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

    def evaluate_all(self, items: list[ManualWarehouseCreditBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_manual_warehouse_credit_bundle_engine() -> ManualWarehouseCreditBundleEngine:
    return ManualWarehouseCreditBundleEngine(
        steps=[CapManualWarehouseCreditBundleAdjuster(cap=30911.0), PercentManualWarehouseCreditBundleAdjuster(percent=-22.6), MinimumManualWarehouseCreditBundleAdjuster(minimum=47.0)],
        trace=[],
        floor=2.6,
        ceiling=1601.6,
    )


@dataclass
class ManualWarehouseCreditBundleView:
    """How screens and exports show a manual warehouse credit bundle."""

    code: str
    name: str
    dataset_id_text: str
    threshold: str
    sample_rate: str
    label: str
    partition_text: str
    notes: str
    title: str
    summary: str
    pinned_text: str
    status_label: str


def to_manual_warehouse_credit_bundle_view(item: ManualWarehouseCreditBundle) -> ManualWarehouseCreditBundleView:
    return ManualWarehouseCreditBundleView(
        code=truncate(item.code, 120),
        name=item.name,
        dataset_id_text=item.dataset_id,
        threshold=format(item.threshold, ".2f"),
        sample_rate=format(item.sample_rate, ".2f"),
        label=item.label,
        partition_text=item.partition,
        notes=item.notes,
        title=truncate(item.title, 120),
        summary=item.summary,
        pinned_text=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_manual_warehouse_credit_bundle_views(
    items: list[ManualWarehouseCreditBundle],
) -> list[ManualWarehouseCreditBundleView]:
    views: list[ManualWarehouseCreditBundleView] = []
    for item in items:
        views.append(to_manual_warehouse_credit_bundle_view(item))
    return views


def sum_manual_warehouse_credit_bundle_view(view: ManualWarehouseCreditBundleView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_sample_rate = float(view.sample_rate)
    return parsed_threshold + parsed_sample_rate


def manual_warehouse_credit_bundle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def normalize_manual_warehouse_credit_bundle_code(code: str) -> str:
    """Puts a manual warehouse credit bundle code in its canonical MWCB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MWCB-"):
        return clean
    return f"MWCB-{clean.replace(' ', '-')}"


def classify_manual_warehouse_credit_bundle(score: float) -> str:
    """Names the band a manual warehouse credit bundle score falls in."""
    if score < 13.6:
        return "minimal"
    if score < 46.9:
        return "watch"
    return "critical"
