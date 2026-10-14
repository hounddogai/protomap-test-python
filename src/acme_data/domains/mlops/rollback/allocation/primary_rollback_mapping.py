"""Primary rollback mappings: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class PrimaryRollbackMappingStatus(StrEnum):
    """Where a primary rollback mapping is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PrimaryRollbackMapping:
    """The record of a primary rollback mapping and its current status."""

    code: str
    title: str
    model_id: str
    pinned: bool
    phone: str
    score: float
    status: PrimaryRollbackMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryRollbackMappingStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PrimaryRollbackMappingStatus) -> bool:
        match self.status:
            case PrimaryRollbackMappingStatus.NEW:
                match next_:
                    case PrimaryRollbackMappingStatus.QUEUED | PrimaryRollbackMappingStatus.FAILED:
                        return True
                return False
            case PrimaryRollbackMappingStatus.QUEUED:
                return next_ == PrimaryRollbackMappingStatus.DONE
            case PrimaryRollbackMappingStatus.RUNNING:
                match next_:
                    case PrimaryRollbackMappingStatus.DONE | PrimaryRollbackMappingStatus.FAILED:
                        return True
                return False
            case PrimaryRollbackMappingStatus.DONE:
                return next_ == PrimaryRollbackMappingStatus.FAILED
        return False

    def move_to(self, next_: PrimaryRollbackMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary rollback mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> PrimaryRollbackMapping:
        return PrimaryRollbackMapping(
            code=self.code,
            title=self.title,
            model_id=self.model_id,
            pinned=self.pinned,
            phone=self.phone,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_primary_rollback_mapping(code: str, title: str) -> PrimaryRollbackMapping:
    """Starts a primary rollback mapping in status new."""
    return PrimaryRollbackMapping(
        code=code,
        title=title,
        model_id="",
        pinned=False,
        phone="",
        score=0.0,
        status=PrimaryRollbackMappingStatus.NEW,
    )


class PrimaryRollbackMappingRule(Protocol):
    """A rule a primary rollback mapping must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryRollbackMapping) -> list[str]: ...


@dataclass
class PrimaryRollbackMappingPhoneLengthRule:
    max_length: int

    def check(self, item: PrimaryRollbackMapping) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryRollbackMappingCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryRollbackMapping) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryRollbackMappingRequiredPhoneRule:
    message: str

    def check(self, item: PrimaryRollbackMapping) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryRollbackMappingTitleLengthRule:
    max_length: int

    def check(self, item: PrimaryRollbackMapping) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryRollbackMappingValidator:
    """Runs every rule of a primary rollback mapping."""

    rules: list[PrimaryRollbackMappingRule]

    def validate(self, item: PrimaryRollbackMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryRollbackMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryRollbackMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_rollback_mapping_validator() -> PrimaryRollbackMappingValidator:
    return PrimaryRollbackMappingValidator(
        rules=[PrimaryRollbackMappingPhoneLengthRule(max_length=32), PrimaryRollbackMappingCodeLengthRule(max_length=64), PrimaryRollbackMappingRequiredPhoneRule(message="primary rollback mapping needs this field"), PrimaryRollbackMappingTitleLengthRule(max_length=86400)],
    )


class PrimaryRollbackMappingModifier(Protocol):
    """One step of the primary rollback mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryRollbackMapping, value: float) -> float: ...


@dataclass
class TieredPrimaryRollbackMappingAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryRollbackMapping, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentPrimaryRollbackMappingAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryRollbackMapping, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingPrimaryRollbackMappingAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryRollbackMapping, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PrimaryRollbackMappingScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: PrimaryRollbackMapping, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class PrimaryRollbackMappingEngine:
    """Runs the primary rollback mapping steps in order and keeps a trace of each."""

    steps: list[PrimaryRollbackMappingModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PrimaryRollbackMapping) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryRollbackMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_primary_rollback_mapping_engine() -> PrimaryRollbackMappingEngine:
    return PrimaryRollbackMappingEngine(
        steps=[TieredPrimaryRollbackMappingAdjuster(bounds=[2929.0, 4993.0, 8791.0], rates=[1.06, 0.83, 0.87]), PercentPrimaryRollbackMappingAdjuster(percent=-0.9), RoundingPrimaryRollbackMappingAdjuster(step=0.05), PrimaryRollbackMappingScoreOffsetAdjuster(weight=0.78)],
        trace=[],
        floor=1.9,
        ceiling=11178.9,
    )


@dataclass
class PrimaryRollbackMappingView:
    """How screens and exports show a primary rollback mapping."""

    code: str
    title_text: str
    model_id_text: str
    pinned: str
    phone: str
    score: str
    status_label: str


def to_primary_rollback_mapping_view(item: PrimaryRollbackMapping) -> PrimaryRollbackMappingView:
    return PrimaryRollbackMappingView(
        code=item.code,
        title_text=item.title,
        model_id_text=item.model_id,
        pinned=f"{item.pinned}",
        phone=truncate(item.phone, 120),
        score=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_primary_rollback_mapping_views(items: list[PrimaryRollbackMapping]) -> list[PrimaryRollbackMappingView]:
    views: list[PrimaryRollbackMappingView] = []
    for item in items:
        views.append(to_primary_rollback_mapping_view(item))
    return views


def sum_primary_rollback_mapping_view(view: PrimaryRollbackMappingView) -> float:
    parsed_score = float(view.score)
    return parsed_score


def primary_rollback_mapping_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.68
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_primary_rollback_mapping_code(code: str) -> str:
    """Puts a primary rollback mapping code in its canonical PRM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PRM-"):
        return clean
    return f"PRM-{clean.replace(' ', '-')}"


def merge_primary_rollback_mapping_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def primary_rollback_mapping_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400
