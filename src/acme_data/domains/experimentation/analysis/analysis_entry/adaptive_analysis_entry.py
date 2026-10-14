"""Adaptive analysis entries: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class AdaptiveAnalysisEntryStatus(StrEnum):
    """Where a adaptive analysis entry is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class AdaptiveAnalysisEntry:
    """One adaptive analysis entry, with what the planners need to act on it."""

    code: str
    title: str
    window_days: int
    created_at: int
    locale: str
    description: str
    revision: int
    currency: str
    version: int
    score: float
    status: AdaptiveAnalysisEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveAnalysisEntryStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveAnalysisEntryStatus) -> bool:
        match self.status:
            case AdaptiveAnalysisEntryStatus.CREATED:
                return next_ == AdaptiveAnalysisEntryStatus.VALIDATED
            case AdaptiveAnalysisEntryStatus.VALIDATED:
                return next_ == AdaptiveAnalysisEntryStatus.PUBLISHED or next_ == AdaptiveAnalysisEntryStatus.RETIRED
            case AdaptiveAnalysisEntryStatus.PUBLISHED:
                return next_ == AdaptiveAnalysisEntryStatus.RETIRED
        return False

    def move_to(self, next_: AdaptiveAnalysisEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive analysis entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_volume(self) -> float:
        return round(float(self.version) - self.score, 2)

    def copy(self) -> AdaptiveAnalysisEntry:
        return AdaptiveAnalysisEntry(
            code=self.code,
            title=self.title,
            window_days=self.window_days,
            created_at=self.created_at,
            locale=self.locale,
            description=self.description,
            revision=self.revision,
            currency=self.currency,
            version=self.version,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_adaptive_analysis_entry(code: str, title: str) -> AdaptiveAnalysisEntry:
    """Starts a adaptive analysis entry in status created."""
    return AdaptiveAnalysisEntry(
        code=code,
        title=title,
        window_days=0,
        created_at=0,
        locale="",
        description="",
        revision=0,
        currency="",
        version=0,
        score=0.0,
        status=AdaptiveAnalysisEntryStatus.CREATED,
    )


class AdaptiveAnalysisEntryRule(Protocol):
    """A rule a adaptive analysis entry must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveAnalysisEntry) -> list[str]: ...


@dataclass
class AdaptiveAnalysisEntryRequiredLocaleRule:
    message: str

    def check(self, item: AdaptiveAnalysisEntry) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveAnalysisEntryWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveAnalysisEntry) -> list[str]:
        value = item.window_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"window days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"window days {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveAnalysisEntryCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveAnalysisEntry) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveAnalysisEntryAllowedTitleRule:
    allowed: list[str]

    def check(self, item: AdaptiveAnalysisEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is above maximum"]
        return []


@dataclass
class AdaptiveAnalysisEntryRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveAnalysisEntry) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveAnalysisEntryValidator:
    """Runs every rule of a adaptive analysis entry."""

    rules: list[AdaptiveAnalysisEntryRule]

    def validate(self, item: AdaptiveAnalysisEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveAnalysisEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveAnalysisEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_analysis_entry_validator() -> AdaptiveAnalysisEntryValidator:
    return AdaptiveAnalysisEntryValidator(
        rules=[AdaptiveAnalysisEntryRequiredLocaleRule(message="adaptive analysis entry needs an entry"), AdaptiveAnalysisEntryWindowDaysRangeRule(min=80, max=3600), AdaptiveAnalysisEntryCodeLengthRule(max_length=32), AdaptiveAnalysisEntryAllowedTitleRule(allowed=["pending", "scheduled", "lenient"]), AdaptiveAnalysisEntryRequiredCodeRule(message="adaptive analysis entry needs a value")],
    )


class AdaptiveAnalysisEntryStore(Protocol):
    """Keeps adaptive analysis entries by code."""

    def find(self, code: str) -> AdaptiveAnalysisEntry | None: ...

    def save(self, item: AdaptiveAnalysisEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveAnalysisEntry]: ...


@dataclass
class MemoryAdaptiveAnalysisEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveAnalysisEntry]
    order: list[str]

    def find(self, code: str) -> AdaptiveAnalysisEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveAnalysisEntry) -> None:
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

    def list(self) -> list[AdaptiveAnalysisEntry]:
        out: list[AdaptiveAnalysisEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_analysis_entry_store() -> AdaptiveAnalysisEntryStore:
    return MemoryAdaptiveAnalysisEntryStore(items={}, order=[])


@dataclass
class CachedAdaptiveAnalysisEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveAnalysisEntryStore
    entries: dict[str, AdaptiveAnalysisEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveAnalysisEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveAnalysisEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveAnalysisEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveAnalysisEntry]:
        return self.inner.list()


def new_cached_adaptive_analysis_entry_store(
    inner: MemoryAdaptiveAnalysisEntryStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveAnalysisEntryStore:
    return CachedAdaptiveAnalysisEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveAnalysisEntryQuery:
    """Selects adaptive analysis entries. Empty fields match all."""

    locale: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveAnalysisEntry) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveAnalysisEntry]) -> list[AdaptiveAnalysisEntry]:
        matched: list[AdaptiveAnalysisEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_analysis_entries(
    store: AdaptiveAnalysisEntryStore,
    query: AdaptiveAnalysisEntryQuery,
) -> list[AdaptiveAnalysisEntry]:
    return query.apply(store.list())


class AdaptiveAnalysisEntryFactor(Protocol):
    """One step of the adaptive analysis entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveAnalysisEntry, value: float) -> float: ...


@dataclass
class AdaptiveAnalysisEntryCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: AdaptiveAnalysisEntry, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class FlaggedAdaptiveAnalysisEntryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveAnalysisEntry, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentAdaptiveAnalysisEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveAnalysisEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumAdaptiveAnalysisEntryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveAnalysisEntry, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingAdaptiveAnalysisEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveAnalysisEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapAdaptiveAnalysisEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveAnalysisEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class AdaptiveAnalysisEntryEngine:
    """Runs the adaptive analysis entry steps in order and keeps a trace of each."""

    steps: list[AdaptiveAnalysisEntryFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AdaptiveAnalysisEntry) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[AdaptiveAnalysisEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_adaptive_analysis_entry_engine(flags: Registry) -> AdaptiveAnalysisEntryEngine:
    return AdaptiveAnalysisEntryEngine(
        steps=[AdaptiveAnalysisEntryCreatedAtOffsetAdjuster(weight=0.46), FlaggedAdaptiveAnalysisEntryAdjuster(flags=flags, flag="adaptive-analysis-entry-strict", percent=8.6), PercentAdaptiveAnalysisEntryAdjuster(percent=-2.1), MinimumAdaptiveAnalysisEntryAdjuster(minimum=37.0), RoundingAdaptiveAnalysisEntryAdjuster(step=5.0), CapAdaptiveAnalysisEntryAdjuster(cap=11255.0)],
        trace=[],
        floor=2.9,
        ceiling=52974.6,
    )


@dataclass
class AdaptiveAnalysisEntryService:
    """Moves adaptive analysis entries through their life cycle and keeps a journal of what it did."""

    store: AdaptiveAnalysisEntryStore
    validator: AdaptiveAnalysisEntryValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveAnalysisEntryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive analysis entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveAnalysisEntryStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive analysis entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveAnalysisEntryStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive analysis entry {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_adaptive_analysis_entry_service(
    store: AdaptiveAnalysisEntryStore,
    clock: Clock,
    flags: Registry,
) -> AdaptiveAnalysisEntryService:
    return AdaptiveAnalysisEntryService(
        store=store,
        validator=default_adaptive_analysis_entry_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_analysis_entry_engine(flags),
    )


def normalize_adaptive_analysis_entry_code(code: str) -> str:
    """Puts a adaptive analysis entry code in its canonical AAE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AAE-"):
        return clean
    return f"AAE-{clean.replace(' ', '-')}"


def adaptive_analysis_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.65
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
