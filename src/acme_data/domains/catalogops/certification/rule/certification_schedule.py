"""Certification schedules: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class CertificationScheduleStatus(StrEnum):
    """Where a certification schedule is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class CertificationSchedule:
    """A certification schedule as the certification team keeps it."""

    code: str
    label: str
    rate: float
    approved: bool
    updated_at: int
    owner_team: str
    name: str
    status: CertificationScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CertificationScheduleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: CertificationScheduleStatus) -> bool:
        match self.status:
            case CertificationScheduleStatus.OPEN:
                match next_:
                    case CertificationScheduleStatus.IN_REVIEW:
                        return True
                return False
            case CertificationScheduleStatus.IN_REVIEW:
                return next_ == CertificationScheduleStatus.REOPENED or next_ == CertificationScheduleStatus.ARCHIVED
            case CertificationScheduleStatus.RESOLVED:
                return next_ == CertificationScheduleStatus.REOPENED
            case CertificationScheduleStatus.REOPENED:
                match next_:
                    case CertificationScheduleStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: CertificationScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"certification schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def net_load(self) -> float:
        return round(self.rate - float(self.updated_at), 2)

    def copy(self) -> CertificationSchedule:
        return CertificationSchedule(
            code=self.code,
            label=self.label,
            rate=self.rate,
            approved=self.approved,
            updated_at=self.updated_at,
            owner_team=self.owner_team,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_certification_schedule(code: str, label: str) -> CertificationSchedule:
    """Starts a certification schedule in status open."""
    return CertificationSchedule(
        code=code,
        label=label,
        rate=0.0,
        approved=False,
        updated_at=0,
        owner_team="",
        name="",
        status=CertificationScheduleStatus.OPEN,
    )


class CertificationScheduleRule(Protocol):
    """A rule a certification schedule must pass. Check returns its problems, or none."""

    def check(self, item: CertificationSchedule) -> list[str]: ...


@dataclass
class CertificationScheduleCodeLengthRule:
    max_length: int

    def check(self, item: CertificationSchedule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CertificationScheduleRequiredNameRule:
    message: str

    def check(self, item: CertificationSchedule) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationScheduleApprovedGuardRule:
    limit: float

    def check(self, item: CertificationSchedule) -> list[str]:
        if item.approved and item.rate > self.limit:
            return [f"rate {item.rate} exceeds {self.limit} while approved"]
        return []


@dataclass
class CertificationScheduleOwnerTeamLengthRule:
    max_length: int

    def check(self, item: CertificationSchedule) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CertificationScheduleValidator:
    """Runs every rule of a certification schedule."""

    rules: list[CertificationScheduleRule]

    def validate(self, item: CertificationSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CertificationSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CertificationSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_certification_schedule_validator() -> CertificationScheduleValidator:
    return CertificationScheduleValidator(
        rules=[CertificationScheduleCodeLengthRule(max_length=16), CertificationScheduleRequiredNameRule(message="certification schedule needs a value"), CertificationScheduleApprovedGuardRule(limit=2.8), CertificationScheduleOwnerTeamLengthRule(max_length=64)],
    )


class CertificationScheduleStore(Protocol):
    """Keeps certification schedules by code."""

    def find(self, code: str) -> CertificationSchedule | None: ...

    def save(self, item: CertificationSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CertificationSchedule]: ...


@dataclass
class MemoryCertificationScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CertificationSchedule]
    order: list[str]

    def find(self, code: str) -> CertificationSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CertificationSchedule) -> None:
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

    def list(self) -> list[CertificationSchedule]:
        out: list[CertificationSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_certification_schedule_store() -> CertificationScheduleStore:
    return MemoryCertificationScheduleStore(items={}, order=[])


@dataclass
class CachedCertificationScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCertificationScheduleStore
    entries: dict[str, CertificationSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CertificationSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CertificationSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CertificationSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CertificationSchedule]:
        return self.inner.list()


def new_cached_certification_schedule_store(
    inner: MemoryCertificationScheduleStore,
    ttl: int,
    clock: Clock,
) -> CertificationScheduleStore:
    return CachedCertificationScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CertificationScheduleQuery:
    """Selects certification schedules. Empty fields match all."""

    owner_team: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: CertificationSchedule) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CertificationSchedule]) -> list[CertificationSchedule]:
        matched: list[CertificationSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_certification_schedules(
    store: CertificationScheduleStore,
    query: CertificationScheduleQuery,
) -> list[CertificationSchedule]:
    return query.apply(store.list())


class CertificationScheduleFactor(Protocol):
    """One step of the certification schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CertificationSchedule, value: float) -> float: ...


@dataclass
class RoundingCertificationScheduleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CertificationSchedule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CertificationScheduleUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: CertificationSchedule, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class OwnerTeamCertificationScheduleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: CertificationSchedule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CertificationScheduleEngine:
    """Runs the certification schedule steps in order and keeps a trace of each."""

    steps: list[CertificationScheduleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CertificationSchedule) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CertificationSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_certification_schedule_engine() -> CertificationScheduleEngine:
    return CertificationScheduleEngine(
        steps=[RoundingCertificationScheduleAdjuster(step=0.25), CertificationScheduleUpdatedAtOffsetAdjuster(weight=1.27), OwnerTeamCertificationScheduleAdjuster(factors={"west": 1.25})],
        trace=[],
        floor=3.9,
        ceiling=18871.5,
    )


def certification_schedule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def classify_certification_schedule(score: float) -> str:
    """Names the band a certification schedule score falls in."""
    if score < 60.3:
        return "elevated"
    if score < 67.1:
        return "medium"
    return "minimal"
