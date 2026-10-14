"""Regional evaluation schedules: the record, its validation rules, stores, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.deployment.entry.deployment_window import DeploymentWindow
from acme_data.domains.mlops.deployment.entry.scheduled_deployment_audit import (
    normalize_scheduled_deployment_audit_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class RegionalEvaluationScheduleStatus(StrEnum):
    """Where a regional evaluation schedule is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RegionalEvaluationSchedule:
    """The record of a regional evaluation schedule and its current status."""

    code: str
    label: str
    grace_days: int
    watermark: int
    score: float
    contact_email: str
    maximum: float
    region: str
    status: RegionalEvaluationScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalEvaluationScheduleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RegionalEvaluationScheduleStatus) -> bool:
        match self.status:
            case RegionalEvaluationScheduleStatus.IDLE:
                match next_:
                    case RegionalEvaluationScheduleStatus.DRAINING:
                        return True
                return False
            case RegionalEvaluationScheduleStatus.WARMING:
                match next_:
                    case RegionalEvaluationScheduleStatus.DRAINING | RegionalEvaluationScheduleStatus.STOPPED:
                        return True
                return False
            case RegionalEvaluationScheduleStatus.READY:
                return next_ == RegionalEvaluationScheduleStatus.DRAINING or next_ == RegionalEvaluationScheduleStatus.STOPPED
            case RegionalEvaluationScheduleStatus.DRAINING:
                match next_:
                    case RegionalEvaluationScheduleStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalEvaluationScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional evaluation schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_exposure(self) -> float:
        return round(self.maximum + self.score, 2)

    def copy(self) -> RegionalEvaluationSchedule:
        return RegionalEvaluationSchedule(
            code=self.code,
            label=self.label,
            grace_days=self.grace_days,
            watermark=self.watermark,
            score=self.score,
            contact_email=self.contact_email,
            maximum=self.maximum,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_regional_evaluation_schedule(code: str, label: str) -> RegionalEvaluationSchedule:
    """Starts a regional evaluation schedule in status idle."""
    return RegionalEvaluationSchedule(
        code=code,
        label=label,
        grace_days=0,
        watermark=0,
        score=0.0,
        contact_email="",
        maximum=0.0,
        region="",
        status=RegionalEvaluationScheduleStatus.IDLE,
    )


class RegionalEvaluationScheduleRule(Protocol):
    """A rule a regional evaluation schedule must pass. Check returns its problems, or none."""

    def check(self, item: RegionalEvaluationSchedule) -> list[str]: ...


@dataclass
class RegionalEvaluationScheduleCodePrefixRule:
    prefix: str

    def check(self, item: RegionalEvaluationSchedule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalEvaluationScheduleScoreRangeRule:
    min: float
    max: float

    def check(self, item: RegionalEvaluationSchedule) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalEvaluationScheduleRegionLengthRule:
    max_length: int

    def check(self, item: RegionalEvaluationSchedule) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalEvaluationScheduleMaximumRangeRule:
    min: float
    max: float

    def check(self, item: RegionalEvaluationSchedule) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class RegionalEvaluationScheduleValidator:
    """Runs every rule of a regional evaluation schedule."""

    rules: list[RegionalEvaluationScheduleRule]

    def validate(self, item: RegionalEvaluationSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalEvaluationSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalEvaluationSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_evaluation_schedule_validator() -> RegionalEvaluationScheduleValidator:
    return RegionalEvaluationScheduleValidator(
        rules=[RegionalEvaluationScheduleCodePrefixRule(prefix="ACM"), RegionalEvaluationScheduleScoreRangeRule(min=6.8, max=3521.8), RegionalEvaluationScheduleRegionLengthRule(max_length=80), RegionalEvaluationScheduleMaximumRangeRule(min=8.6, max=1845.1)],
    )


class RegionalEvaluationScheduleStore(Protocol):
    """Keeps regional evaluation schedules by code."""

    def find(self, code: str) -> RegionalEvaluationSchedule | None: ...

    def save(self, item: RegionalEvaluationSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalEvaluationSchedule]: ...


@dataclass
class MemoryRegionalEvaluationScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalEvaluationSchedule]
    order: list[str]

    def find(self, code: str) -> RegionalEvaluationSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalEvaluationSchedule) -> None:
        if item.code not in self.items:
            self.order.append(item.code)
        self.items[item.code] = item

    def remove(self, code: str) -> bool:
        if code not in self.items:
            return False
        self.items.pop(code, None)
        kept: list[str] = []
        for existing in self.order:
            if existing != code:
                kept.append(existing)
        self.order = kept
        return True

    def list(self) -> list[RegionalEvaluationSchedule]:
        out: list[RegionalEvaluationSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_evaluation_schedule_store() -> RegionalEvaluationScheduleStore:
    return MemoryRegionalEvaluationScheduleStore(items={}, order=[])


@dataclass
class CachedRegionalEvaluationScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalEvaluationScheduleStore
    entries: dict[str, RegionalEvaluationSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalEvaluationSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalEvaluationSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalEvaluationSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalEvaluationSchedule]:
        return self.inner.list()


def new_cached_regional_evaluation_schedule_store(
    inner: MemoryRegionalEvaluationScheduleStore,
    ttl: int,
    clock: Clock,
) -> RegionalEvaluationScheduleStore:
    return CachedRegionalEvaluationScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalEvaluationScheduleQuery:
    """Selects regional evaluation schedules. Empty fields match all."""

    region: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalEvaluationSchedule) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalEvaluationSchedule]) -> list[RegionalEvaluationSchedule]:
        matched: list[RegionalEvaluationSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_evaluation_schedules(
    store: RegionalEvaluationScheduleStore,
    query: RegionalEvaluationScheduleQuery,
) -> list[RegionalEvaluationSchedule]:
    return query.apply(store.list())


@dataclass
class RegionalEvaluationScheduleDesk:
    """Moves regional evaluation schedules through their life cycle and keeps a journal of what it did."""

    store: RegionalEvaluationScheduleStore
    validator: RegionalEvaluationScheduleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional evaluation schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalEvaluationScheduleStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional evaluation schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalEvaluationScheduleStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_regional_evaluation_schedule_desk(
    store: RegionalEvaluationScheduleStore,
    clock: Clock,
) -> RegionalEvaluationScheduleDesk:
    return RegionalEvaluationScheduleDesk(
        store=store,
        validator=default_regional_evaluation_schedule_validator(),
        clock=clock,
        journal=[],
    )


def regional_evaluation_schedule_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def regional_evaluation_schedule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def regional_evaluation_schedule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.02
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_deployment_windows_for_schedule(items: list[DeploymentWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_regional_evaluation_schedules_from_window(
    items: list[DeploymentWindow],
) -> list[RegionalEvaluationSchedule]:
    out: list[RegionalEvaluationSchedule] = []
    for item in items:
        derived = new_regional_evaluation_schedule(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def balance_regional_evaluation_schedule(item: RegionalEvaluationSchedule) -> str:
    return normalize_scheduled_deployment_audit_code(item.code)
