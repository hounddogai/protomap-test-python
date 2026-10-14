"""Glossary term metrics: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class GlossaryTermMetricStatus(StrEnum):
    """Where a glossary term metric is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class GlossaryTermMetric:
    """One glossary term metric, with what the planners need to act on it."""

    code: str
    title: str
    maximum: float
    region: str
    pinned: bool
    created_at: int
    status: GlossaryTermMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlossaryTermMetricStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: GlossaryTermMetricStatus) -> bool:
        match self.status:
            case GlossaryTermMetricStatus.IDLE:
                return next_ == GlossaryTermMetricStatus.STOPPED
            case GlossaryTermMetricStatus.WARMING:
                match next_:
                    case GlossaryTermMetricStatus.READY:
                        return True
                return False
            case GlossaryTermMetricStatus.READY:
                return next_ == GlossaryTermMetricStatus.DRAINING or next_ == GlossaryTermMetricStatus.STOPPED
            case GlossaryTermMetricStatus.DRAINING:
                return next_ == GlossaryTermMetricStatus.STOPPED
        return False

    def move_to(self, next_: GlossaryTermMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"glossary term metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_value(self) -> float:
        return round(float(self.created_at) * self.maximum, 2)

    def copy(self) -> GlossaryTermMetric:
        return GlossaryTermMetric(
            code=self.code,
            title=self.title,
            maximum=self.maximum,
            region=self.region,
            pinned=self.pinned,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_glossary_term_metric(code: str, title: str) -> GlossaryTermMetric:
    """Starts a glossary term metric in status idle."""
    return GlossaryTermMetric(
        code=code,
        title=title,
        maximum=0.0,
        region="",
        pinned=False,
        created_at=0,
        status=GlossaryTermMetricStatus.IDLE,
    )


class GlossaryTermMetricRule(Protocol):
    """A rule a glossary term metric must pass. Check returns its problems, or none."""

    def check(self, item: GlossaryTermMetric) -> list[str]: ...


@dataclass
class GlossaryTermMetricMaximumRangeRule:
    min: float
    max: float

    def check(self, item: GlossaryTermMetric) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class GlossaryTermMetricPinnedGuardRule:
    limit: float

    def check(self, item: GlossaryTermMetric) -> list[str]:
        if item.pinned and item.maximum > self.limit:
            return [f"maximum {item.maximum} exceeds {self.limit} while pinned"]
        return []


@dataclass
class GlossaryTermMetricRequiredCodeRule:
    message: str

    def check(self, item: GlossaryTermMetric) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlossaryTermMetricTitleLengthRule:
    max_length: int

    def check(self, item: GlossaryTermMetric) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlossaryTermMetricCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: GlossaryTermMetric) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlossaryTermMetricValidator:
    """Runs every rule of a glossary term metric."""

    rules: list[GlossaryTermMetricRule]

    def validate(self, item: GlossaryTermMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlossaryTermMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlossaryTermMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_glossary_term_metric_validator() -> GlossaryTermMetricValidator:
    return GlossaryTermMetricValidator(
        rules=[GlossaryTermMetricMaximumRangeRule(min=3.8, max=2129.4), GlossaryTermMetricPinnedGuardRule(limit=3.5), GlossaryTermMetricRequiredCodeRule(message="glossary term metric needs this field"), GlossaryTermMetricTitleLengthRule(max_length=80), GlossaryTermMetricCreatedAtRangeRule(min=16, max=120)],
    )


class GlossaryTermMetricStore(Protocol):
    """Keeps glossary term metrics by code."""

    def find(self, code: str) -> GlossaryTermMetric | None: ...

    def save(self, item: GlossaryTermMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlossaryTermMetric]: ...


@dataclass
class MemoryGlossaryTermMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlossaryTermMetric]
    order: list[str]

    def find(self, code: str) -> GlossaryTermMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlossaryTermMetric) -> None:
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

    def list(self) -> list[GlossaryTermMetric]:
        out: list[GlossaryTermMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_glossary_term_metric_store() -> GlossaryTermMetricStore:
    return MemoryGlossaryTermMetricStore(items={}, order=[])


@dataclass
class CachedGlossaryTermMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlossaryTermMetricStore
    entries: dict[str, GlossaryTermMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlossaryTermMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlossaryTermMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlossaryTermMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlossaryTermMetric]:
        return self.inner.list()


def new_cached_glossary_term_metric_store(
    inner: MemoryGlossaryTermMetricStore,
    ttl: int,
    clock: Clock,
) -> GlossaryTermMetricStore:
    return CachedGlossaryTermMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlossaryTermMetricQuery:
    """Selects glossary term metrics. Empty fields match all."""

    region: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlossaryTermMetric) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlossaryTermMetric]) -> list[GlossaryTermMetric]:
        matched: list[GlossaryTermMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_glossary_term_metrics(
    store: GlossaryTermMetricStore,
    query: GlossaryTermMetricQuery,
) -> list[GlossaryTermMetric]:
    return query.apply(store.list())


@dataclass
class GlossaryTermMetricDesk:
    """Moves glossary term metrics through their life cycle and keeps a journal of what it did."""

    store: GlossaryTermMetricStore
    validator: GlossaryTermMetricValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"glossary term metric {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlossaryTermMetricStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"glossary term metric {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlossaryTermMetricStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_glossary_term_metric_desk(store: GlossaryTermMetricStore, clock: Clock) -> GlossaryTermMetricDesk:
    return GlossaryTermMetricDesk(
        store=store,
        validator=default_glossary_term_metric_validator(),
        clock=clock,
        journal=[],
    )


def glossary_term_metric_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def normalize_glossary_term_metric_code(code: str) -> str:
    """Puts a glossary term metric code in its canonical GTM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GTM-"):
        return clean
    return f"GTM-{clean.replace(' ', '-')}"
