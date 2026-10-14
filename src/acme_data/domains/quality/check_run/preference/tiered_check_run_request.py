"""Tiered check run requests: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredCheckRunRequestStatus(StrEnum):
    """Where a tiered check run request is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class TieredCheckRunRequest:
    """A tiered check run request. Its code is unique within a tenant."""

    code: str
    name: str
    approved: bool
    visible: bool
    label: str
    notes: str
    expires_at: int
    threshold: float
    null_ratio: float
    currency: str
    limit: int
    status: TieredCheckRunRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredCheckRunRequestStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: TieredCheckRunRequestStatus) -> bool:
        match self.status:
            case TieredCheckRunRequestStatus.OPEN:
                return next_ == TieredCheckRunRequestStatus.RESOLVED or next_ == TieredCheckRunRequestStatus.ARCHIVED
            case TieredCheckRunRequestStatus.IN_REVIEW:
                match next_:
                    case TieredCheckRunRequestStatus.REOPENED | TieredCheckRunRequestStatus.ARCHIVED:
                        return True
                return False
            case TieredCheckRunRequestStatus.RESOLVED:
                return next_ == TieredCheckRunRequestStatus.ARCHIVED
            case TieredCheckRunRequestStatus.REOPENED:
                return next_ == TieredCheckRunRequestStatus.ARCHIVED
        return False

    def move_to(self, next_: TieredCheckRunRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered check run request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{'tiered check run request'} {self.code}"

    def effective_value(self) -> float:
        return round(float(self.expires_at) + float(self.limit), 2)

    def copy(self) -> TieredCheckRunRequest:
        return TieredCheckRunRequest(
            code=self.code,
            name=self.name,
            approved=self.approved,
            visible=self.visible,
            label=self.label,
            notes=self.notes,
            expires_at=self.expires_at,
            threshold=self.threshold,
            null_ratio=self.null_ratio,
            currency=self.currency,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_tiered_check_run_request(code: str, name: str) -> TieredCheckRunRequest:
    """Starts a tiered check run request in status open."""
    return TieredCheckRunRequest(
        code=code,
        name=name,
        approved=False,
        visible=False,
        label="",
        notes="",
        expires_at=0,
        threshold=0.0,
        null_ratio=0.0,
        currency="",
        limit=0,
        status=TieredCheckRunRequestStatus.OPEN,
    )


class TieredCheckRunRequestRule(Protocol):
    """A rule a tiered check run request must pass. Check returns its problems, or none."""

    def check(self, item: TieredCheckRunRequest) -> list[str]: ...


@dataclass
class TieredCheckRunRequestThresholdRangeRule:
    min: float
    max: float

    def check(self, item: TieredCheckRunRequest) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredCheckRunRequestApprovedGuardRule:
    limit: int

    def check(self, item: TieredCheckRunRequest) -> list[str]:
        if item.approved and item.expires_at > self.limit:
            return [f"expires at {item.expires_at} exceeds {self.limit} while approved"]
        return []


@dataclass
class TieredCheckRunRequestNameLengthRule:
    max_length: int

    def check(self, item: TieredCheckRunRequest) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredCheckRunRequestRequiredNotesRule:
    message: str

    def check(self, item: TieredCheckRunRequest) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredCheckRunRequestLimitRangeRule:
    min: int
    max: int

    def check(self, item: TieredCheckRunRequest) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class TieredCheckRunRequestValidator:
    """Runs every rule of a tiered check run request."""

    rules: list[TieredCheckRunRequestRule]

    def validate(self, item: TieredCheckRunRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredCheckRunRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredCheckRunRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_check_run_request_validator() -> TieredCheckRunRequestValidator:
    return TieredCheckRunRequestValidator(
        rules=[TieredCheckRunRequestThresholdRangeRule(min=0.6, max=1001.6), TieredCheckRunRequestApprovedGuardRule(limit=1000), TieredCheckRunRequestNameLengthRule(max_length=120), TieredCheckRunRequestRequiredNotesRule(message="tiered check run request needs an entry"), TieredCheckRunRequestLimitRangeRule(min=32, max=86400)],
    )


class TieredCheckRunRequestFactor(Protocol):
    """One step of the tiered check run request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredCheckRunRequest, value: float) -> float: ...


@dataclass
class PercentTieredCheckRunRequestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredCheckRunRequest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredCheckRunRequestLimitOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus limit times {self.weight}"

    def adjust(self, item: TieredCheckRunRequest, value: float) -> float:
        return value + float(item.limit) * self.weight


@dataclass
class FlaggedTieredCheckRunRequestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredCheckRunRequest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredCheckRunRequestEngine:
    """Runs the tiered check run request steps in order and keeps a trace of each."""

    steps: list[TieredCheckRunRequestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: TieredCheckRunRequest) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[TieredCheckRunRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_tiered_check_run_request_engine(flags: Registry) -> TieredCheckRunRequestEngine:
    return TieredCheckRunRequestEngine(
        steps=[PercentTieredCheckRunRequestAdjuster(percent=10.5), TieredCheckRunRequestLimitOffsetAdjuster(weight=1.77), FlaggedTieredCheckRunRequestAdjuster(flags=flags, flag="tiered-check-run-request-fallback", percent=3.4)],
        trace=[],
        floor=0.8,
        ceiling=83463.6,
    )


@dataclass
class TieredCheckRunRequestReport:
    """Totals of tiered check run requests by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_tiered_check_run_request_report(
    title: str,
    items: list[TieredCheckRunRequest],
    clock: Clock,
) -> TieredCheckRunRequestReport:
    groups: dict[str, list[TieredCheckRunRequest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TieredCheckRunRequest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_value()), 2)
        counts[key] = len(members)
    return TieredCheckRunRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def tiered_check_run_request_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def tiered_check_run_request_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.66
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_tiered_check_run_request_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_tiered_check_run_request_code(code: str) -> str:
    """Puts a tiered check run request code in its canonical TCRR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TCRR-"):
        return clean
    return f"TCRR-{clean.replace(' ', '-')}"
