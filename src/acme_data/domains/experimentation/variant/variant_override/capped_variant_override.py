"""Capped variant overrides: the record, its calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class CappedVariantOverrideStatus(StrEnum):
    """Where a capped variant override is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class CappedVariantOverride:
    """One capped variant override, with what the planners need to act on it."""

    code: str
    name: str
    currency: str
    revision: int
    accuracy: float
    status: CappedVariantOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedVariantOverrideStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: CappedVariantOverrideStatus) -> bool:
        match self.status:
            case CappedVariantOverrideStatus.OPEN:
                return next_ == CappedVariantOverrideStatus.RESOLVED or next_ == CappedVariantOverrideStatus.REOPENED
            case CappedVariantOverrideStatus.IN_REVIEW:
                return next_ == CappedVariantOverrideStatus.RESOLVED or next_ == CappedVariantOverrideStatus.ARCHIVED
            case CappedVariantOverrideStatus.RESOLVED:
                return next_ == CappedVariantOverrideStatus.REOPENED or next_ == CappedVariantOverrideStatus.ARCHIVED
            case CappedVariantOverrideStatus.REOPENED:
                return next_ == CappedVariantOverrideStatus.ARCHIVED
        return False

    def move_to(self, next_: CappedVariantOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped variant override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_exposure(self) -> float:
        return round(self.accuracy - float(self.revision), 2)

    def copy(self) -> CappedVariantOverride:
        return CappedVariantOverride(
            code=self.code,
            name=self.name,
            currency=self.currency,
            revision=self.revision,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_capped_variant_override(code: str, name: str) -> CappedVariantOverride:
    """Starts a capped variant override in status open."""
    return CappedVariantOverride(
        code=code,
        name=name,
        currency="",
        revision=0,
        accuracy=0.0,
        status=CappedVariantOverrideStatus.OPEN,
    )


class CappedVariantOverrideStep(Protocol):
    """One step of the capped variant override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedVariantOverride, value: float) -> float: ...


@dataclass
class NameCappedVariantOverrideAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: CappedVariantOverride, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentCappedVariantOverrideAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedVariantOverride, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedCappedVariantOverrideAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedVariantOverride, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CappedVariantOverrideEngine:
    """Runs the capped variant override steps in order and keeps a trace of each."""

    steps: list[CappedVariantOverrideStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CappedVariantOverride) -> float:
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

    def evaluate_all(self, items: list[CappedVariantOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_capped_variant_override_engine(flags: Registry) -> CappedVariantOverrideEngine:
    return CappedVariantOverrideEngine(
        steps=[NameCappedVariantOverrideAdjuster(factors={"south": 1.34, "central": 0.89, "online": 1.17}), PercentCappedVariantOverrideAdjuster(percent=14.2), FlaggedCappedVariantOverrideAdjuster(flags=flags, flag="capped-variant-override-fallback", percent=7.8)],
        trace=[],
        floor=2.1,
        ceiling=51959.6,
    )


@dataclass
class CappedVariantOverrideView:
    """How screens and exports show a capped variant override."""

    code: str
    name: str
    currency: str
    revision: str
    accuracy_text: str
    status_label: str


def to_capped_variant_override_view(item: CappedVariantOverride) -> CappedVariantOverrideView:
    return CappedVariantOverrideView(
        code=item.code,
        name=item.name,
        currency=item.currency,
        revision=str(item.revision),
        accuracy_text=format(item.accuracy, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_capped_variant_override_views(items: list[CappedVariantOverride]) -> list[CappedVariantOverrideView]:
    views: list[CappedVariantOverrideView] = []
    for item in items:
        views.append(to_capped_variant_override_view(item))
    return views


def sum_capped_variant_override_view(view: CappedVariantOverrideView) -> float:
    parsed_revision = int(view.revision)
    parsed_accuracy = float(view.accuracy_text)
    return float(parsed_revision) + parsed_accuracy


def merge_capped_variant_override_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def capped_variant_override_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def capped_variant_override_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.45
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
