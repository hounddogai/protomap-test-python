"""Default incident ledgers: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class DefaultIncidentLedgerStatus(StrEnum):
    """Where a default incident ledger is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class DefaultIncidentLedger:
    """A default incident ledger as the incident team keeps it."""

    code: str
    label: str
    limit: int
    job_id: str
    locale: str
    summary: str
    updated_at: int
    name: str
    status: DefaultIncidentLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultIncidentLedgerStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: DefaultIncidentLedgerStatus) -> bool:
        match self.status:
            case DefaultIncidentLedgerStatus.OPEN:
                return next_ == DefaultIncidentLedgerStatus.IN_REVIEW or next_ == DefaultIncidentLedgerStatus.ARCHIVED
            case DefaultIncidentLedgerStatus.IN_REVIEW:
                match next_:
                    case DefaultIncidentLedgerStatus.ARCHIVED:
                        return True
                return False
            case DefaultIncidentLedgerStatus.RESOLVED:
                match next_:
                    case DefaultIncidentLedgerStatus.ARCHIVED:
                        return True
                return False
            case DefaultIncidentLedgerStatus.REOPENED:
                match next_:
                    case DefaultIncidentLedgerStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultIncidentLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default incident ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def adjusted_total(self) -> float:
        return round(float(self.limit) * float(self.updated_at), 2)

    def copy(self) -> DefaultIncidentLedger:
        return DefaultIncidentLedger(
            code=self.code,
            label=self.label,
            limit=self.limit,
            job_id=self.job_id,
            locale=self.locale,
            summary=self.summary,
            updated_at=self.updated_at,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_default_incident_ledger(code: str, label: str) -> DefaultIncidentLedger:
    """Starts a default incident ledger in status open."""
    return DefaultIncidentLedger(
        code=code,
        label=label,
        limit=0,
        job_id="",
        locale="",
        summary="",
        updated_at=0,
        name="",
        status=DefaultIncidentLedgerStatus.OPEN,
    )


class DefaultIncidentLedgerRule(Protocol):
    """A rule a default incident ledger must pass. Check returns its problems, or none."""

    def check(self, item: DefaultIncidentLedger) -> list[str]: ...


@dataclass
class DefaultIncidentLedgerLocaleLengthRule:
    max_length: int

    def check(self, item: DefaultIncidentLedger) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultIncidentLedgerCodeLengthRule:
    max_length: int

    def check(self, item: DefaultIncidentLedger) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultIncidentLedgerAllowedLocaleRule:
    allowed: list[str]

    def check(self, item: DefaultIncidentLedger) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.locale) in self.allowed:
            return [f"locale {item.locale} is not allowed"]
        return []


@dataclass
class DefaultIncidentLedgerValidator:
    """Runs every rule of a default incident ledger."""

    rules: list[DefaultIncidentLedgerRule]

    def validate(self, item: DefaultIncidentLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultIncidentLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultIncidentLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_incident_ledger_validator() -> DefaultIncidentLedgerValidator:
    return DefaultIncidentLedgerValidator(
        rules=[DefaultIncidentLedgerLocaleLengthRule(max_length=64), DefaultIncidentLedgerCodeLengthRule(max_length=120), DefaultIncidentLedgerAllowedLocaleRule(allowed=["rolling"])],
    )


class DefaultIncidentLedgerAdjuster(Protocol):
    """One step of the default incident ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultIncidentLedger, value: float) -> float: ...


@dataclass
class LocaleDefaultIncidentLedgerAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: DefaultIncidentLedger, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class DefaultIncidentLedgerLimitOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus limit times {self.weight}"

    def adjust(self, item: DefaultIncidentLedger, value: float) -> float:
        return value + float(item.limit) * self.weight


@dataclass
class CapDefaultIncidentLedgerAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultIncidentLedger, value: float) -> float:
        return min(value, self.cap)


@dataclass
class DefaultIncidentLedgerEngine:
    """Runs the default incident ledger steps in order and keeps a trace of each."""

    steps: list[DefaultIncidentLedgerAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DefaultIncidentLedger) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[DefaultIncidentLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_default_incident_ledger_engine() -> DefaultIncidentLedgerEngine:
    return DefaultIncidentLedgerEngine(
        steps=[LocaleDefaultIncidentLedgerAdjuster(factors={"north": 0.75}), DefaultIncidentLedgerLimitOffsetAdjuster(weight=0.44), CapDefaultIncidentLedgerAdjuster(cap=46700.0)],
        trace=[],
        floor=4.3,
        ceiling=98202.4,
    )


def default_incident_ledger_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def classify_default_incident_ledger(score: float) -> str:
    """Names the band a default incident ledger score falls in."""
    if score < 75.3:
        return "critical"
    if score < 83.9:
        return "low"
    return "high"


def probe_default_incident_ledger() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-incident-ledger")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_default_incident_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
