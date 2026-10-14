"""Global schema records: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize


class GlobalSchemaRecordStatus(StrEnum):
    """Where a global schema record is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class GlobalSchemaRecord:
    """A global schema record as the schema team keeps it."""

    code: str
    title: str
    weight: float
    tags: list[str]
    ends_at: int
    notes: str
    watermark: int
    status: GlobalSchemaRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalSchemaRecordStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: GlobalSchemaRecordStatus) -> bool:
        match self.status:
            case GlobalSchemaRecordStatus.IDLE:
                match next_:
                    case GlobalSchemaRecordStatus.WARMING:
                        return True
                return False
            case GlobalSchemaRecordStatus.WARMING:
                return next_ == GlobalSchemaRecordStatus.DRAINING or next_ == GlobalSchemaRecordStatus.STOPPED
            case GlobalSchemaRecordStatus.READY:
                return next_ == GlobalSchemaRecordStatus.DRAINING or next_ == GlobalSchemaRecordStatus.STOPPED
            case GlobalSchemaRecordStatus.DRAINING:
                match next_:
                    case GlobalSchemaRecordStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalSchemaRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global schema record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_value(self) -> float:
        return round(float(self.watermark) * float(self.ends_at), 2)

    def copy(self) -> GlobalSchemaRecord:
        return GlobalSchemaRecord(
            code=self.code,
            title=self.title,
            weight=self.weight,
            tags=self.tags,
            ends_at=self.ends_at,
            notes=self.notes,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_global_schema_record(code: str, title: str) -> GlobalSchemaRecord:
    """Starts a global schema record in status idle."""
    return GlobalSchemaRecord(
        code=code,
        title=title,
        weight=0.0,
        tags=[],
        ends_at=0,
        notes="",
        watermark=0,
        status=GlobalSchemaRecordStatus.IDLE,
    )


class GlobalSchemaRecordRule(Protocol):
    """A rule a global schema record must pass. Check returns its problems, or none."""

    def check(self, item: GlobalSchemaRecord) -> list[str]: ...


@dataclass
class GlobalSchemaRecordRequiredCodeRule:
    message: str

    def check(self, item: GlobalSchemaRecord) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalSchemaRecordCodePrefixRule:
    prefix: str

    def check(self, item: GlobalSchemaRecord) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalSchemaRecordRequiredTitleRule:
    message: str

    def check(self, item: GlobalSchemaRecord) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalSchemaRecordValidator:
    """Runs every rule of a global schema record."""

    rules: list[GlobalSchemaRecordRule]

    def validate(self, item: GlobalSchemaRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalSchemaRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalSchemaRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_schema_record_validator() -> GlobalSchemaRecordValidator:
    return GlobalSchemaRecordValidator(
        rules=[GlobalSchemaRecordRequiredCodeRule(message="global schema record needs this field"), GlobalSchemaRecordCodePrefixRule(prefix="X"), GlobalSchemaRecordRequiredTitleRule(message="global schema record needs a value")],
    )


class GlobalSchemaRecordAdjuster(Protocol):
    """One step of the global schema record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalSchemaRecord, value: float) -> float: ...


@dataclass
class MinimumGlobalSchemaRecordAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalSchemaRecord, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentGlobalSchemaRecordAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalSchemaRecord, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapGlobalSchemaRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalSchemaRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TitleGlobalSchemaRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: GlobalSchemaRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class GlobalSchemaRecordEngine:
    """Runs the global schema record steps in order and keeps a trace of each."""

    steps: list[GlobalSchemaRecordAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: GlobalSchemaRecord) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalSchemaRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_global_schema_record_engine() -> GlobalSchemaRecordEngine:
    return GlobalSchemaRecordEngine(
        steps=[MinimumGlobalSchemaRecordAdjuster(minimum=13.5), PercentGlobalSchemaRecordAdjuster(percent=-10.1), CapGlobalSchemaRecordAdjuster(cap=2711.0), TitleGlobalSchemaRecordAdjuster(factors={"north": 1.3, "retail": 0.77})],
        trace=[],
        floor=3.0,
        ceiling=79614.8,
    )


def merge_global_schema_record_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_global_schema_record_code(code: str) -> str:
    """Puts a global schema record code in its canonical GSR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GSR-"):
        return clean
    return f"GSR-{clean.replace(' ', '-')}"


def classify_global_schema_record(score: float) -> str:
    """Names the band a global schema record score falls in."""
    if score < 25.7:
        return "critical"
    if score < 52.7:
        return "ok"
    return "low"


def global_schema_record_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.61
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
