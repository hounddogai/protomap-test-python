"""Fallback schedule drafts: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.text import normalize


class FallbackScheduleDraftStatus(StrEnum):
    """Where a fallback schedule draft is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class FallbackScheduleDraft:
    """One fallback schedule draft, with what the planners need to act on it."""

    code: str
    name: str
    score: float
    retries: int
    contact_email: str
    schema_version: int
    status: FallbackScheduleDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackScheduleDraftStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: FallbackScheduleDraftStatus) -> bool:
        match self.status:
            case FallbackScheduleDraftStatus.NEW:
                return next_ == FallbackScheduleDraftStatus.RUNNING or next_ == FallbackScheduleDraftStatus.DONE
            case FallbackScheduleDraftStatus.QUEUED:
                return next_ == FallbackScheduleDraftStatus.DONE
            case FallbackScheduleDraftStatus.RUNNING:
                return next_ == FallbackScheduleDraftStatus.DONE or next_ == FallbackScheduleDraftStatus.FAILED
            case FallbackScheduleDraftStatus.DONE:
                return next_ == FallbackScheduleDraftStatus.FAILED
        return False

    def move_to(self, next_: FallbackScheduleDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback schedule draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'fallback schedule draft'} {self.code}"

    def effective_total(self) -> float:
        return round(self.score + float(self.retries), 2)

    def copy(self) -> FallbackScheduleDraft:
        return FallbackScheduleDraft(
            code=self.code,
            name=self.name,
            score=self.score,
            retries=self.retries,
            contact_email=self.contact_email,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_fallback_schedule_draft(code: str, name: str) -> FallbackScheduleDraft:
    """Starts a fallback schedule draft in status new."""
    return FallbackScheduleDraft(
        code=code,
        name=name,
        score=0.0,
        retries=0,
        contact_email="",
        schema_version=0,
        status=FallbackScheduleDraftStatus.NEW,
    )


class FallbackScheduleDraftRule(Protocol):
    """A rule a fallback schedule draft must pass. Check returns its problems, or none."""

    def check(self, item: FallbackScheduleDraft) -> list[str]: ...


@dataclass
class FallbackScheduleDraftCodePrefixRule:
    prefix: str

    def check(self, item: FallbackScheduleDraft) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackScheduleDraftSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: FallbackScheduleDraft) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class FallbackScheduleDraftRetriesRangeRule:
    min: int
    max: int

    def check(self, item: FallbackScheduleDraft) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class FallbackScheduleDraftValidator:
    """Runs every rule of a fallback schedule draft."""

    rules: list[FallbackScheduleDraftRule]

    def validate(self, item: FallbackScheduleDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackScheduleDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackScheduleDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_schedule_draft_validator() -> FallbackScheduleDraftValidator:
    return FallbackScheduleDraftValidator(
        rules=[FallbackScheduleDraftCodePrefixRule(prefix="X"), FallbackScheduleDraftSchemaVersionRangeRule(min=120, max=3600), FallbackScheduleDraftRetriesRangeRule(min=255, max=3600)],
    )


class FallbackScheduleDraftStore(Protocol):
    """Keeps fallback schedule drafts by code."""

    def find(self, code: str) -> FallbackScheduleDraft | None: ...

    def save(self, item: FallbackScheduleDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackScheduleDraft]: ...


@dataclass
class MemoryFallbackScheduleDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackScheduleDraft]
    order: list[str]

    def find(self, code: str) -> FallbackScheduleDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackScheduleDraft) -> None:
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

    def list(self) -> list[FallbackScheduleDraft]:
        out: list[FallbackScheduleDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_schedule_draft_store() -> FallbackScheduleDraftStore:
    return MemoryFallbackScheduleDraftStore(items={}, order=[])


@dataclass
class CachedFallbackScheduleDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackScheduleDraftStore
    entries: dict[str, FallbackScheduleDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackScheduleDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackScheduleDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackScheduleDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackScheduleDraft]:
        return self.inner.list()


def new_cached_fallback_schedule_draft_store(
    inner: MemoryFallbackScheduleDraftStore,
    ttl: int,
    clock: Clock,
) -> FallbackScheduleDraftStore:
    return CachedFallbackScheduleDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackScheduleDraftQuery:
    """Selects fallback schedule drafts. Empty fields match all."""

    name: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackScheduleDraft) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackScheduleDraft]) -> list[FallbackScheduleDraft]:
        matched: list[FallbackScheduleDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_schedule_drafts(
    store: FallbackScheduleDraftStore,
    query: FallbackScheduleDraftQuery,
) -> list[FallbackScheduleDraft]:
    return query.apply(store.list())


class FallbackScheduleDraftStep(Protocol):
    """One step of the fallback schedule draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackScheduleDraft, value: float) -> float: ...


@dataclass
class NameFallbackScheduleDraftAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: FallbackScheduleDraft, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FallbackScheduleDraftScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: FallbackScheduleDraft, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class MinimumFallbackScheduleDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackScheduleDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedFallbackScheduleDraftAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackScheduleDraft, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredFallbackScheduleDraftAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackScheduleDraft, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentFallbackScheduleDraftAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackScheduleDraft, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FallbackScheduleDraftEngine:
    """Runs the fallback schedule draft steps in order and keeps a trace of each."""

    steps: list[FallbackScheduleDraftStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: FallbackScheduleDraft) -> float:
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

    def evaluate_all(self, items: list[FallbackScheduleDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_fallback_schedule_draft_engine(flags: Registry) -> FallbackScheduleDraftEngine:
    return FallbackScheduleDraftEngine(
        steps=[NameFallbackScheduleDraftAdjuster(factors={"retail": 1.24}), FallbackScheduleDraftScoreOffsetAdjuster(weight=0.66), MinimumFallbackScheduleDraftAdjuster(minimum=21.0), FlaggedFallbackScheduleDraftAdjuster(flags=flags, flag="fallback-schedule-draft-scheduled", percent=7.1), TieredFallbackScheduleDraftAdjuster(bounds=[470.0, 6852.0], rates=[0.95, 1.05]), PercentFallbackScheduleDraftAdjuster(percent=-13.3)],
        trace=[],
        floor=4.9,
        ceiling=39832.6,
    )


@dataclass
class FallbackScheduleDraftView:
    """How screens and exports show a fallback schedule draft."""

    code: str
    name: str
    score: str
    retries_text: str
    contact_email_text: str
    schema_version: str
    status_label: str


def to_fallback_schedule_draft_view(item: FallbackScheduleDraft) -> FallbackScheduleDraftView:
    return FallbackScheduleDraftView(
        code=item.code,
        name=item.name,
        score=format(item.score, ".2f"),
        retries_text=str(item.retries),
        contact_email_text=item.contact_email,
        schema_version=str(item.schema_version),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_schedule_draft_views(items: list[FallbackScheduleDraft]) -> list[FallbackScheduleDraftView]:
    views: list[FallbackScheduleDraftView] = []
    for item in items:
        views.append(to_fallback_schedule_draft_view(item))
    return views


def sum_fallback_schedule_draft_view(view: FallbackScheduleDraftView) -> float:
    parsed_score = float(view.score)
    parsed_retries = int(view.retries_text)
    parsed_schema_version = int(view.schema_version)
    return parsed_score + float(parsed_retries) + float(parsed_schema_version)


@dataclass
class FallbackScheduleDraftManager:
    """Moves fallback schedule drafts through their life cycle and keeps a journal of what it did."""

    store: FallbackScheduleDraftStore
    validator: FallbackScheduleDraftValidator
    clock: Clock
    journal: list[str]
    engine: FallbackScheduleDraftEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback schedule draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackScheduleDraftStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback schedule draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackScheduleDraftStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback schedule draft {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_fallback_schedule_draft_manager(
    store: FallbackScheduleDraftStore,
    clock: Clock,
    flags: Registry,
) -> FallbackScheduleDraftManager:
    return FallbackScheduleDraftManager(
        store=store,
        validator=default_fallback_schedule_draft_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_schedule_draft_engine(flags),
    )


def classify_fallback_schedule_draft(score: float) -> str:
    """Names the band a fallback schedule draft score falls in."""
    if score < 11.8:
        return "medium"
    if score < 70.5:
        return "elevated"
    return "ok"


def fallback_schedule_draft_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 74206.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 74206.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_fallback_schedule_draft_code(code: str) -> str:
    """Puts a fallback schedule draft code in its canonical FSD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FSD-"):
        return clean
    return f"FSD-{clean.replace(' ', '-')}"
