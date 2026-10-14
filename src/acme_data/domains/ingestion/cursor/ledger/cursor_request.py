"""Cursor requests: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize, truncate


class CursorRequestStatus(StrEnum):
    """Where a cursor request is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class CursorRequest:
    """One cursor request, with what the planners need to act on it."""

    code: str
    label: str
    expires_at: int
    cost: float
    starts_at: int
    schema_version: int
    margin: float
    floor_value: float
    freshness_hours: int
    revision: int
    status: CursorRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CursorRequestStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: CursorRequestStatus) -> bool:
        match self.status:
            case CursorRequestStatus.NEW:
                return next_ == CursorRequestStatus.QUEUED or next_ == CursorRequestStatus.FAILED
            case CursorRequestStatus.QUEUED:
                return next_ == CursorRequestStatus.FAILED
            case CursorRequestStatus.RUNNING:
                return next_ == CursorRequestStatus.FAILED
            case CursorRequestStatus.DONE:
                match next_:
                    case CursorRequestStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: CursorRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cursor request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{'cursor request'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(float(self.revision) + self.floor_value, 2)

    def copy(self) -> CursorRequest:
        return CursorRequest(
            code=self.code,
            label=self.label,
            expires_at=self.expires_at,
            cost=self.cost,
            starts_at=self.starts_at,
            schema_version=self.schema_version,
            margin=self.margin,
            floor_value=self.floor_value,
            freshness_hours=self.freshness_hours,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_cursor_request(code: str, label: str) -> CursorRequest:
    """Starts a cursor request in status new."""
    return CursorRequest(
        code=code,
        label=label,
        expires_at=0,
        cost=0.0,
        starts_at=0,
        schema_version=0,
        margin=0.0,
        floor_value=0.0,
        freshness_hours=0,
        revision=0,
        status=CursorRequestStatus.NEW,
    )


class CursorRequestRule(Protocol):
    """A rule a cursor request must pass. Check returns its problems, or none."""

    def check(self, item: CursorRequest) -> list[str]: ...


@dataclass
class CursorRequestCodePrefixRule:
    prefix: str

    def check(self, item: CursorRequest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CursorRequestSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: CursorRequest) -> list[str]:
        value = item.schema_version
        if value < self.min or value > self.max:
            return [f"schema version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CursorRequestCodeLengthRule:
    max_length: int

    def check(self, item: CursorRequest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CursorRequestRequiredLabelRule:
    message: str

    def check(self, item: CursorRequest) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class CursorRequestCostRangeRule:
    min: float
    max: float

    def check(self, item: CursorRequest) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class CursorRequestStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: CursorRequest) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CursorRequestValidator:
    """Runs every rule of a cursor request."""

    rules: list[CursorRequestRule]

    def validate(self, item: CursorRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CursorRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CursorRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cursor_request_validator() -> CursorRequestValidator:
    return CursorRequestValidator(
        rules=[CursorRequestCodePrefixRule(prefix="OPS"), CursorRequestSchemaVersionRangeRule(min=32, max=80), CursorRequestCodeLengthRule(max_length=120), CursorRequestRequiredLabelRule(message="cursor request needs this field"), CursorRequestCostRangeRule(min=0.6, max=3437.5), CursorRequestStartsAtRangeRule(min=32, max=255)],
    )


class CursorRequestAdjuster(Protocol):
    """One step of the cursor request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CursorRequest, value: float) -> float: ...


@dataclass
class TieredCursorRequestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CursorRequest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LabelCursorRequestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: CursorRequest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumCursorRequestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CursorRequest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedCursorRequestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CursorRequest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapCursorRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CursorRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CursorRequestStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: CursorRequest, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class CursorRequestEngine:
    """Runs the cursor request steps in order and keeps a trace of each."""

    steps: list[CursorRequestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CursorRequest) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CursorRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_cursor_request_engine(flags: Registry) -> CursorRequestEngine:
    return CursorRequestEngine(
        steps=[TieredCursorRequestAdjuster(bounds=[1224.0, 1484.0, 2053.0, 7226.0], rates=[1.04, 1.05, 1.13, 0.95]), LabelCursorRequestAdjuster(factors={"central": 1.1, "west": 0.75, "retail": 1.18}), MinimumCursorRequestAdjuster(minimum=39.6), FlaggedCursorRequestAdjuster(flags=flags, flag="cursor-request-lenient", percent=-7.1), CapCursorRequestAdjuster(cap=23592.0), CursorRequestStartsAtOffsetAdjuster(weight=1.56)],
        trace=[],
        floor=4.2,
        ceiling=3796.8,
    )


@dataclass
class CursorRequestView:
    """How screens and exports show a cursor request."""

    code_text: str
    label: str
    expires_at_text: str
    cost: str
    starts_at_text: str
    schema_version_text: str
    margin: str
    floor_value_text: str
    freshness_hours_text: str
    revision: str
    status_label: str


def to_cursor_request_view(item: CursorRequest) -> CursorRequestView:
    return CursorRequestView(
        code_text=item.code,
        label=truncate(item.label, 120),
        expires_at_text=str(item.expires_at),
        cost=format(item.cost, ".2f"),
        starts_at_text=str(item.starts_at),
        schema_version_text=str(item.schema_version),
        margin=format(item.margin, ".2f"),
        floor_value_text=format(item.floor_value, ".2f"),
        freshness_hours_text=str(item.freshness_hours),
        revision=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_cursor_request_views(items: list[CursorRequest]) -> list[CursorRequestView]:
    views: list[CursorRequestView] = []
    for item in items:
        views.append(to_cursor_request_view(item))
    return views


def sum_cursor_request_view(view: CursorRequestView) -> float:
    parsed_expires_at = int(view.expires_at_text)
    parsed_cost = float(view.cost)
    parsed_starts_at = int(view.starts_at_text)
    return float(parsed_expires_at) + parsed_cost + float(parsed_starts_at)


def merge_cursor_request_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def cursor_request_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400
