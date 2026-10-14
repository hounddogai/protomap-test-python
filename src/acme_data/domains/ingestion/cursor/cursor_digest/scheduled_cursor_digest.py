"""Scheduled cursor digests: the record, its validation rules, stores, calculation, views, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.mapping.default_mapping_segment.adaptive_mapping_rule import (
    adaptive_mapping_rule_bucket,
)
from acme_data.domains.ingestion.mapping.default_mapping_segment.seasonal_mapping_segment import (
    SeasonalMappingSegment,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.text import normalize


class ScheduledCursorDigestStatus(StrEnum):
    """Where a scheduled cursor digest is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ScheduledCursorDigest:
    """One scheduled cursor digest, with what the planners need to act on it."""

    code: str
    title: str
    budget: float
    attempts: int
    approved: bool
    notes: str
    sample_rate: float
    model_id: str
    rate: float
    ceiling: float
    starts_at: int
    status: ScheduledCursorDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledCursorDigestStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ScheduledCursorDigestStatus) -> bool:
        match self.status:
            case ScheduledCursorDigestStatus.OPEN:
                return next_ == ScheduledCursorDigestStatus.IN_REVIEW or next_ == ScheduledCursorDigestStatus.RESOLVED
            case ScheduledCursorDigestStatus.IN_REVIEW:
                match next_:
                    case ScheduledCursorDigestStatus.RESOLVED | ScheduledCursorDigestStatus.ARCHIVED:
                        return True
                return False
            case ScheduledCursorDigestStatus.RESOLVED:
                return next_ == ScheduledCursorDigestStatus.REOPENED or next_ == ScheduledCursorDigestStatus.ARCHIVED
            case ScheduledCursorDigestStatus.REOPENED:
                return next_ == ScheduledCursorDigestStatus.ARCHIVED
        return False

    def move_to(self, next_: ScheduledCursorDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled cursor digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'scheduled cursor digest'} {self.code}"

    def effective_total(self) -> float:
        return round(self.rate + float(self.starts_at), 2)

    def copy(self) -> ScheduledCursorDigest:
        return ScheduledCursorDigest(
            code=self.code,
            title=self.title,
            budget=self.budget,
            attempts=self.attempts,
            approved=self.approved,
            notes=self.notes,
            sample_rate=self.sample_rate,
            model_id=self.model_id,
            rate=self.rate,
            ceiling=self.ceiling,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_scheduled_cursor_digest(code: str, title: str) -> ScheduledCursorDigest:
    """Starts a scheduled cursor digest in status open."""
    return ScheduledCursorDigest(
        code=code,
        title=title,
        budget=0.0,
        attempts=0,
        approved=False,
        notes="",
        sample_rate=0.0,
        model_id="",
        rate=0.0,
        ceiling=0.0,
        starts_at=0,
        status=ScheduledCursorDigestStatus.OPEN,
    )


class ScheduledCursorDigestRule(Protocol):
    """A rule a scheduled cursor digest must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledCursorDigest) -> list[str]: ...


@dataclass
class ScheduledCursorDigestSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledCursorDigest) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledCursorDigestRequiredModelIdRule:
    message: str

    def check(self, item: ScheduledCursorDigest) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledCursorDigestCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledCursorDigest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledCursorDigestApprovedGuardRule:
    limit: float

    def check(self, item: ScheduledCursorDigest) -> list[str]:
        if item.approved and item.budget > self.limit:
            return [f"budget {item.budget} exceeds {self.limit} while approved"]
        return []


@dataclass
class ScheduledCursorDigestRequiredTitleRule:
    message: str

    def check(self, item: ScheduledCursorDigest) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledCursorDigestValidator:
    """Runs every rule of a scheduled cursor digest."""

    rules: list[ScheduledCursorDigestRule]

    def validate(self, item: ScheduledCursorDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledCursorDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledCursorDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_cursor_digest_validator() -> ScheduledCursorDigestValidator:
    return ScheduledCursorDigestValidator(
        rules=[ScheduledCursorDigestSampleRateRangeRule(min=7.8, max=4441.5), ScheduledCursorDigestRequiredModelIdRule(message="scheduled cursor digest needs an entry"), ScheduledCursorDigestCodeLengthRule(max_length=120), ScheduledCursorDigestApprovedGuardRule(limit=5.0), ScheduledCursorDigestRequiredTitleRule(message="scheduled cursor digest needs this field")],
    )


class ScheduledCursorDigestStore(Protocol):
    """Keeps scheduled cursor digests by code."""

    def find(self, code: str) -> ScheduledCursorDigest | None: ...

    def save(self, item: ScheduledCursorDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledCursorDigest]: ...


@dataclass
class MemoryScheduledCursorDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledCursorDigest]
    order: list[str]

    def find(self, code: str) -> ScheduledCursorDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledCursorDigest) -> None:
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

    def list(self) -> list[ScheduledCursorDigest]:
        out: list[ScheduledCursorDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_cursor_digest_store() -> ScheduledCursorDigestStore:
    return MemoryScheduledCursorDigestStore(items={}, order=[])


@dataclass
class CachedScheduledCursorDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledCursorDigestStore
    entries: dict[str, ScheduledCursorDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledCursorDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledCursorDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledCursorDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledCursorDigest]:
        return self.inner.list()


def new_cached_scheduled_cursor_digest_store(
    inner: MemoryScheduledCursorDigestStore,
    ttl: int,
    clock: Clock,
) -> ScheduledCursorDigestStore:
    return CachedScheduledCursorDigestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledCursorDigestQuery:
    """Selects scheduled cursor digests. Empty fields match all."""

    title: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledCursorDigest) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledCursorDigest]) -> list[ScheduledCursorDigest]:
        matched: list[ScheduledCursorDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_cursor_digests(
    store: ScheduledCursorDigestStore,
    query: ScheduledCursorDigestQuery,
) -> list[ScheduledCursorDigest]:
    return query.apply(store.list())


class ScheduledCursorDigestAdjuster(Protocol):
    """One step of the scheduled cursor digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledCursorDigest, value: float) -> float: ...


@dataclass
class CapScheduledCursorDigestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledCursorDigest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredScheduledCursorDigestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledCursorDigest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedScheduledCursorDigestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledCursorDigest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumScheduledCursorDigestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledCursorDigest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ScheduledCursorDigestEngine:
    """Runs the scheduled cursor digest steps in order and keeps a trace of each."""

    steps: list[ScheduledCursorDigestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ScheduledCursorDigest) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[ScheduledCursorDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_scheduled_cursor_digest_engine(flags: Registry) -> ScheduledCursorDigestEngine:
    return ScheduledCursorDigestEngine(
        steps=[CapScheduledCursorDigestAdjuster(cap=48449.0), TieredScheduledCursorDigestAdjuster(bounds=[1316.0, 5087.0, 5320.0], rates=[0.96, 0.91, 0.95]), FlaggedScheduledCursorDigestAdjuster(flags=flags, flag="scheduled-cursor-digest-default", percent=2.2), MinimumScheduledCursorDigestAdjuster(minimum=18.9)],
        trace=[],
        floor=2.9,
        ceiling=28712.4,
    )


@dataclass
class ScheduledCursorDigestView:
    """How screens and exports show a scheduled cursor digest."""

    code_text: str
    title: str
    budget: str
    attempts_text: str
    approved: str
    notes: str
    sample_rate: str
    model_id_text: str
    rate_text: str
    ceiling_text: str
    starts_at: str
    status_label: str


def to_scheduled_cursor_digest_view(item: ScheduledCursorDigest) -> ScheduledCursorDigestView:
    return ScheduledCursorDigestView(
        code_text=item.code,
        title=item.title,
        budget=format(item.budget, ".2f"),
        attempts_text=str(item.attempts),
        approved=f"{item.approved}",
        notes=item.notes,
        sample_rate=format(item.sample_rate, ".2f"),
        model_id_text=item.model_id,
        rate_text=format(item.rate, ".2f"),
        ceiling_text=format(item.ceiling, ".2f"),
        starts_at=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_cursor_digest_views(items: list[ScheduledCursorDigest]) -> list[ScheduledCursorDigestView]:
    views: list[ScheduledCursorDigestView] = []
    for item in items:
        views.append(to_scheduled_cursor_digest_view(item))
    return views


def sum_scheduled_cursor_digest_view(view: ScheduledCursorDigestView) -> float:
    parsed_budget = float(view.budget)
    parsed_attempts = int(view.attempts_text)
    parsed_sample_rate = float(view.sample_rate)
    return parsed_budget + float(parsed_attempts) + parsed_sample_rate


@dataclass
class ScheduledCursorDigestCoordinator:
    """Moves scheduled cursor digests through their life cycle and keeps a journal of what it did."""

    store: ScheduledCursorDigestStore
    validator: ScheduledCursorDigestValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledCursorDigestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled cursor digest {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledCursorDigestStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled cursor digest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledCursorDigestStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled cursor digest {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_scheduled_cursor_digest_coordinator(
    store: ScheduledCursorDigestStore,
    clock: Clock,
    flags: Registry,
) -> ScheduledCursorDigestCoordinator:
    return ScheduledCursorDigestCoordinator(
        store=store,
        validator=default_scheduled_cursor_digest_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_cursor_digest_engine(flags),
    )


def classify_scheduled_cursor_digest(score: float) -> str:
    """Names the band a scheduled cursor digest score falls in."""
    if score < 28.3:
        return "ok"
    if score < 83.6:
        return "low"
    return "elevated"


def scheduled_cursor_digest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def summarize_seasonal_mapping_segments_for_digest(items: list[SeasonalMappingSegment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_scheduled_cursor_digests_from_segment(
    items: list[SeasonalMappingSegment],
) -> list[ScheduledCursorDigest]:
    out: list[ScheduledCursorDigest] = []
    for item in items:
        derived = new_scheduled_cursor_digest(item.code + "-copy", item.label())
        out.append(derived)
    return out


def derive_scheduled_cursor_digest(item: ScheduledCursorDigest) -> str:
    return adaptive_mapping_rule_bucket(item.effective_total())
