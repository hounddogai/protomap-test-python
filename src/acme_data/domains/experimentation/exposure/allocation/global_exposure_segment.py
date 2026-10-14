"""Global exposure segments: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class GlobalExposureSegmentStatus(StrEnum):
    """Where a global exposure segment is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class GlobalExposureSegment:
    """A global exposure segment. Its code is unique within a tenant."""

    code: str
    name: str
    retries: int
    locale: str
    watermark: int
    checksum: str
    quantity: int
    column: str
    phone: str
    attempts: int
    status: GlobalExposureSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalExposureSegmentStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: GlobalExposureSegmentStatus) -> bool:
        match self.status:
            case GlobalExposureSegmentStatus.NEW:
                match next_:
                    case GlobalExposureSegmentStatus.DONE:
                        return True
                return False
            case GlobalExposureSegmentStatus.QUEUED:
                match next_:
                    case GlobalExposureSegmentStatus.RUNNING | GlobalExposureSegmentStatus.DONE:
                        return True
                return False
            case GlobalExposureSegmentStatus.RUNNING:
                match next_:
                    case GlobalExposureSegmentStatus.DONE | GlobalExposureSegmentStatus.FAILED:
                        return True
                return False
            case GlobalExposureSegmentStatus.DONE:
                return next_ == GlobalExposureSegmentStatus.FAILED
        return False

    def move_to(self, next_: GlobalExposureSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global exposure segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def effective_volume(self) -> float:
        return round(float(self.watermark) * float(self.attempts), 2)

    def copy(self) -> GlobalExposureSegment:
        return GlobalExposureSegment(
            code=self.code,
            name=self.name,
            retries=self.retries,
            locale=self.locale,
            watermark=self.watermark,
            checksum=self.checksum,
            quantity=self.quantity,
            column=self.column,
            phone=self.phone,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_global_exposure_segment(code: str, name: str) -> GlobalExposureSegment:
    """Starts a global exposure segment in status new."""
    return GlobalExposureSegment(
        code=code,
        name=name,
        retries=0,
        locale="",
        watermark=0,
        checksum="",
        quantity=0,
        column="",
        phone="",
        attempts=0,
        status=GlobalExposureSegmentStatus.NEW,
    )


class GlobalExposureSegmentRule(Protocol):
    """A rule a global exposure segment must pass. Check returns its problems, or none."""

    def check(self, item: GlobalExposureSegment) -> list[str]: ...


@dataclass
class GlobalExposureSegmentRequiredChecksumRule:
    message: str

    def check(self, item: GlobalExposureSegment) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalExposureSegmentAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: GlobalExposureSegment) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalExposureSegmentCodePrefixRule:
    prefix: str

    def check(self, item: GlobalExposureSegment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalExposureSegmentValidator:
    """Runs every rule of a global exposure segment."""

    rules: list[GlobalExposureSegmentRule]

    def validate(self, item: GlobalExposureSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalExposureSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalExposureSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_exposure_segment_validator() -> GlobalExposureSegmentValidator:
    return GlobalExposureSegmentValidator(
        rules=[GlobalExposureSegmentRequiredChecksumRule(message="global exposure segment needs this field"), GlobalExposureSegmentAttemptsRangeRule(min=1000, max=86400), GlobalExposureSegmentCodePrefixRule(prefix="ACM")],
    )


class GlobalExposureSegmentStep(Protocol):
    """One step of the global exposure segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalExposureSegment, value: float) -> float: ...


@dataclass
class LocaleGlobalExposureSegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: GlobalExposureSegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapGlobalExposureSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalExposureSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class GlobalExposureSegmentRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: GlobalExposureSegment, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class FlaggedGlobalExposureSegmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalExposureSegment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalExposureSegmentEngine:
    """Runs the global exposure segment steps in order and keeps a trace of each."""

    steps: list[GlobalExposureSegmentStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: GlobalExposureSegment) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalExposureSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_global_exposure_segment_engine(flags: Registry) -> GlobalExposureSegmentEngine:
    return GlobalExposureSegmentEngine(
        steps=[LocaleGlobalExposureSegmentAdjuster(factors={"west": 1.16}), CapGlobalExposureSegmentAdjuster(cap=35769.0), GlobalExposureSegmentRetriesOffsetAdjuster(weight=0.67), FlaggedGlobalExposureSegmentAdjuster(flags=flags, flag="global-exposure-segment-weighted", percent=-7.2)],
        trace=[],
        floor=3.6,
        ceiling=15773.2,
    )


@dataclass
class GlobalExposureSegmentView:
    """How screens and exports show a global exposure segment."""

    code: str
    name: str
    retries: str
    locale: str
    watermark: str
    checksum: str
    quantity: str
    column: str
    phone: str
    attempts_text: str
    status_label: str


def to_global_exposure_segment_view(item: GlobalExposureSegment) -> GlobalExposureSegmentView:
    return GlobalExposureSegmentView(
        code=truncate(item.code, 40),
        name=truncate(item.name, 120),
        retries=str(item.retries),
        locale=item.locale,
        watermark=str(item.watermark),
        checksum=item.checksum,
        quantity=str(item.quantity),
        column=truncate(item.column, 40),
        phone=item.phone,
        attempts_text=str(item.attempts),
        status_label=f"{item.status}".upper(),
    )


def to_global_exposure_segment_views(items: list[GlobalExposureSegment]) -> list[GlobalExposureSegmentView]:
    views: list[GlobalExposureSegmentView] = []
    for item in items:
        views.append(to_global_exposure_segment_view(item))
    return views


def sum_global_exposure_segment_view(view: GlobalExposureSegmentView) -> float:
    parsed_retries = int(view.retries)
    parsed_watermark = int(view.watermark)
    parsed_quantity = int(view.quantity)
    return float(parsed_retries) + float(parsed_watermark) + float(parsed_quantity)


def global_exposure_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.74
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def global_exposure_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def probe_global_exposure_segment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-exposure-segment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def global_exposure_segment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 81334.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 81334.0:
            break
        spent += amount
        accepted += 1
    return accepted
