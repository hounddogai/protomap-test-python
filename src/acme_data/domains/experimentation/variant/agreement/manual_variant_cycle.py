"""Manual variant cycles: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class ManualVariantCycleStatus(StrEnum):
    """Where a manual variant cycle is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ManualVariantCycle:
    """A manual variant cycle as the variant team keeps it."""

    code: str
    name: str
    minimum: float
    score: float
    ceiling: float
    rate: float
    watermark: int
    limit: int
    attempts: int
    maximum: float
    status: ManualVariantCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualVariantCycleStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ManualVariantCycleStatus) -> bool:
        match self.status:
            case ManualVariantCycleStatus.DRAFT:
                match next_:
                    case ManualVariantCycleStatus.PENDING | ManualVariantCycleStatus.CLOSED:
                        return True
                return False
            case ManualVariantCycleStatus.PENDING:
                match next_:
                    case ManualVariantCycleStatus.CLOSED:
                        return True
                return False
            case ManualVariantCycleStatus.ACTIVE:
                return next_ == ManualVariantCycleStatus.SUSPENDED
            case ManualVariantCycleStatus.SUSPENDED:
                return next_ == ManualVariantCycleStatus.CLOSED
        return False

    def move_to(self, next_: ManualVariantCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual variant cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'manual variant cycle'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(float(self.limit) + self.maximum, 2)

    def copy(self) -> ManualVariantCycle:
        return ManualVariantCycle(
            code=self.code,
            name=self.name,
            minimum=self.minimum,
            score=self.score,
            ceiling=self.ceiling,
            rate=self.rate,
            watermark=self.watermark,
            limit=self.limit,
            attempts=self.attempts,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_manual_variant_cycle(code: str, name: str) -> ManualVariantCycle:
    """Starts a manual variant cycle in status draft."""
    return ManualVariantCycle(
        code=code,
        name=name,
        minimum=0.0,
        score=0.0,
        ceiling=0.0,
        rate=0.0,
        watermark=0,
        limit=0,
        attempts=0,
        maximum=0.0,
        status=ManualVariantCycleStatus.DRAFT,
    )


class ManualVariantCycleRule(Protocol):
    """A rule a manual variant cycle must pass. Check returns its problems, or none."""

    def check(self, item: ManualVariantCycle) -> list[str]: ...


@dataclass
class ManualVariantCycleScoreRangeRule:
    min: float
    max: float

    def check(self, item: ManualVariantCycle) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualVariantCycleMinimumRangeRule:
    min: float
    max: float

    def check(self, item: ManualVariantCycle) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualVariantCycleRequiredNameRule:
    message: str

    def check(self, item: ManualVariantCycle) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualVariantCycleCodeLengthRule:
    max_length: int

    def check(self, item: ManualVariantCycle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualVariantCycleCeilingRangeRule:
    min: float
    max: float

    def check(self, item: ManualVariantCycle) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class ManualVariantCycleNameLengthRule:
    max_length: int

    def check(self, item: ManualVariantCycle) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualVariantCycleValidator:
    """Runs every rule of a manual variant cycle."""

    rules: list[ManualVariantCycleRule]

    def validate(self, item: ManualVariantCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualVariantCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualVariantCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_variant_cycle_validator() -> ManualVariantCycleValidator:
    return ManualVariantCycleValidator(
        rules=[ManualVariantCycleScoreRangeRule(min=6.0, max=2127.5), ManualVariantCycleMinimumRangeRule(min=0.8, max=1541.0), ManualVariantCycleRequiredNameRule(message="manual variant cycle needs this field"), ManualVariantCycleCodeLengthRule(max_length=16), ManualVariantCycleCeilingRangeRule(min=8.9, max=543.8), ManualVariantCycleNameLengthRule(max_length=80)],
    )


class ManualVariantCycleFactor(Protocol):
    """One step of the manual variant cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualVariantCycle, value: float) -> float: ...


@dataclass
class TieredManualVariantCycleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualVariantCycle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapManualVariantCycleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualVariantCycle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class NameManualVariantCycleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ManualVariantCycle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ManualVariantCycleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: ManualVariantCycle, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class FlaggedManualVariantCycleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualVariantCycle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentManualVariantCycleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualVariantCycle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualVariantCycleEngine:
    """Runs the manual variant cycle steps in order and keeps a trace of each."""

    steps: list[ManualVariantCycleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ManualVariantCycle) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[ManualVariantCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_manual_variant_cycle_engine(flags: Registry) -> ManualVariantCycleEngine:
    return ManualVariantCycleEngine(
        steps=[TieredManualVariantCycleAdjuster(bounds=[5724.0, 9317.0], rates=[0.93, 1.15]), CapManualVariantCycleAdjuster(cap=45944.0), NameManualVariantCycleAdjuster(factors={"retail": 0.72, "east": 1.08, "online": 0.84}), ManualVariantCycleRateOffsetAdjuster(weight=0.67), FlaggedManualVariantCycleAdjuster(flags=flags, flag="manual-variant-cycle-lenient", percent=-4.0), PercentManualVariantCycleAdjuster(percent=-6.3)],
        trace=[],
        floor=4.3,
        ceiling=47047.8,
    )


@dataclass
class ManualVariantCycleView:
    """How screens and exports show a manual variant cycle."""

    code_text: str
    name: str
    minimum_text: str
    score_text: str
    ceiling: str
    rate: str
    watermark_text: str
    limit: str
    attempts: str
    maximum: str
    status_label: str


def to_manual_variant_cycle_view(item: ManualVariantCycle) -> ManualVariantCycleView:
    return ManualVariantCycleView(
        code_text=truncate(item.code, 64),
        name=item.name,
        minimum_text=format(item.minimum, ".2f"),
        score_text=format(item.score, ".2f"),
        ceiling=format(item.ceiling, ".2f"),
        rate=format(item.rate, ".2f"),
        watermark_text=str(item.watermark),
        limit=str(item.limit),
        attempts=str(item.attempts),
        maximum=format(item.maximum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_manual_variant_cycle_views(items: list[ManualVariantCycle]) -> list[ManualVariantCycleView]:
    views: list[ManualVariantCycleView] = []
    for item in items:
        views.append(to_manual_variant_cycle_view(item))
    return views


def sum_manual_variant_cycle_view(view: ManualVariantCycleView) -> float:
    parsed_minimum = float(view.minimum_text)
    parsed_score = float(view.score_text)
    parsed_ceiling = float(view.ceiling)
    return parsed_minimum + parsed_score + parsed_ceiling


def manual_variant_cycle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.98
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_manual_variant_cycle_code(code: str) -> str:
    """Puts a manual variant cycle code in its canonical MVC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MVC-"):
        return clean
    return f"MVC-{clean.replace(' ', '-')}"


def merge_manual_variant_cycle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
