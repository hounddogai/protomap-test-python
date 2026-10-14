"""Lenient parameter estimates: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class LenientParameterEstimateStatus(StrEnum):
    """Where a lenient parameter estimate is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LenientParameterEstimate:
    """A lenient parameter estimate. Its code is unique within a tenant."""

    code: str
    label: str
    version: int
    contact_email: str
    ends_at: int
    source: str
    partition: str
    freshness_hours: int
    duration_minutes: int
    status: LenientParameterEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientParameterEstimateStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LenientParameterEstimateStatus) -> bool:
        match self.status:
            case LenientParameterEstimateStatus.PLANNED:
                match next_:
                    case LenientParameterEstimateStatus.IN_PROGRESS | LenientParameterEstimateStatus.COMPLETED:
                        return True
                return False
            case LenientParameterEstimateStatus.SCHEDULED:
                return next_ == LenientParameterEstimateStatus.COMPLETED
            case LenientParameterEstimateStatus.IN_PROGRESS:
                return next_ == LenientParameterEstimateStatus.CANCELLED
            case LenientParameterEstimateStatus.COMPLETED:
                return next_ == LenientParameterEstimateStatus.CANCELLED
        return False

    def move_to(self, next_: LenientParameterEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient parameter estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{'lenient parameter estimate'} {self.code}"

    def adjusted_load(self) -> float:
        return round(float(self.ends_at) - float(self.version), 2)

    def copy(self) -> LenientParameterEstimate:
        return LenientParameterEstimate(
            code=self.code,
            label=self.label,
            version=self.version,
            contact_email=self.contact_email,
            ends_at=self.ends_at,
            source=self.source,
            partition=self.partition,
            freshness_hours=self.freshness_hours,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_lenient_parameter_estimate(code: str, label: str) -> LenientParameterEstimate:
    """Starts a lenient parameter estimate in status planned."""
    return LenientParameterEstimate(
        code=code,
        label=label,
        version=0,
        contact_email="",
        ends_at=0,
        source="",
        partition="",
        freshness_hours=0,
        duration_minutes=0,
        status=LenientParameterEstimateStatus.PLANNED,
    )


class LenientParameterEstimateRule(Protocol):
    """A rule a lenient parameter estimate must pass. Check returns its problems, or none."""

    def check(self, item: LenientParameterEstimate) -> list[str]: ...


@dataclass
class LenientParameterEstimateContactEmailLengthRule:
    max_length: int

    def check(self, item: LenientParameterEstimate) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientParameterEstimateEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: LenientParameterEstimate) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class LenientParameterEstimateFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: LenientParameterEstimate) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class LenientParameterEstimateValidator:
    """Runs every rule of a lenient parameter estimate."""

    rules: list[LenientParameterEstimateRule]

    def validate(self, item: LenientParameterEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientParameterEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientParameterEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_parameter_estimate_validator() -> LenientParameterEstimateValidator:
    return LenientParameterEstimateValidator(
        rules=[LenientParameterEstimateContactEmailLengthRule(max_length=3600), LenientParameterEstimateEndsAtRangeRule(min=255, max=1000), LenientParameterEstimateFreshnessHoursRangeRule(min=120, max=3600)],
    )


class LenientParameterEstimateStore(Protocol):
    """Keeps lenient parameter estimates by code."""

    def find(self, code: str) -> LenientParameterEstimate | None: ...

    def save(self, item: LenientParameterEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientParameterEstimate]: ...


@dataclass
class MemoryLenientParameterEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientParameterEstimate]
    order: list[str]

    def find(self, code: str) -> LenientParameterEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientParameterEstimate) -> None:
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

    def list(self) -> list[LenientParameterEstimate]:
        out: list[LenientParameterEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_parameter_estimate_store() -> LenientParameterEstimateStore:
    return MemoryLenientParameterEstimateStore(items={}, order=[])


@dataclass
class CachedLenientParameterEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientParameterEstimateStore
    entries: dict[str, LenientParameterEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientParameterEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientParameterEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientParameterEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientParameterEstimate]:
        return self.inner.list()


def new_cached_lenient_parameter_estimate_store(
    inner: MemoryLenientParameterEstimateStore,
    ttl: int,
    clock: Clock,
) -> LenientParameterEstimateStore:
    return CachedLenientParameterEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientParameterEstimateQuery:
    """Selects lenient parameter estimates. Empty fields match all."""

    source: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientParameterEstimate) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientParameterEstimate]) -> list[LenientParameterEstimate]:
        matched: list[LenientParameterEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_parameter_estimates(
    store: LenientParameterEstimateStore,
    query: LenientParameterEstimateQuery,
) -> list[LenientParameterEstimate]:
    return query.apply(store.list())


@dataclass
class LenientParameterEstimateView:
    """How screens and exports show a lenient parameter estimate."""

    code: str
    label: str
    version_text: str
    contact_email: str
    ends_at: str
    source: str
    partition: str
    freshness_hours_text: str
    duration_minutes_text: str
    status_label: str


def to_lenient_parameter_estimate_view(item: LenientParameterEstimate) -> LenientParameterEstimateView:
    return LenientParameterEstimateView(
        code=item.code,
        label=item.label,
        version_text=str(item.version),
        contact_email=item.contact_email,
        ends_at=str(item.ends_at),
        source=item.source,
        partition=item.partition,
        freshness_hours_text=str(item.freshness_hours),
        duration_minutes_text=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_parameter_estimate_views(
    items: list[LenientParameterEstimate],
) -> list[LenientParameterEstimateView]:
    views: list[LenientParameterEstimateView] = []
    for item in items:
        views.append(to_lenient_parameter_estimate_view(item))
    return views


def sum_lenient_parameter_estimate_view(view: LenientParameterEstimateView) -> float:
    parsed_version = int(view.version_text)
    parsed_ends_at = int(view.ends_at)
    parsed_freshness_hours = int(view.freshness_hours_text)
    return float(parsed_version) + float(parsed_ends_at) + float(parsed_freshness_hours)


@dataclass
class LenientParameterEstimateDesk:
    """Moves lenient parameter estimates through their life cycle and keeps a journal of what it did."""

    store: LenientParameterEstimateStore
    validator: LenientParameterEstimateValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient parameter estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientParameterEstimateStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient parameter estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientParameterEstimateStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_lenient_parameter_estimate_desk(
    store: LenientParameterEstimateStore,
    clock: Clock,
) -> LenientParameterEstimateDesk:
    return LenientParameterEstimateDesk(
        store=store,
        validator=default_lenient_parameter_estimate_validator(),
        clock=clock,
        journal=[],
    )


def lenient_parameter_estimate_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def classify_lenient_parameter_estimate(score: float) -> str:
    """Names the band a lenient parameter estimate score falls in."""
    if score < 61.5:
        return "critical"
    if score < 74.8:
        return "low"
    if score < 91.8:
        return "high"
    return "medium"


def lenient_parameter_estimate_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.4
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
