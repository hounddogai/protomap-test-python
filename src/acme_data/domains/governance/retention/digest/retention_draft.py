"""Retention drafts: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class RetentionDraftStatus(StrEnum):
    """Where a retention draft is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RetentionDraft:
    """One retention draft, with what the planners need to act on it."""

    code: str
    label: str
    budget: float
    channel: str
    grace_days: int
    duration_minutes: int
    score: float
    country: str
    status: RetentionDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RetentionDraftStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RetentionDraftStatus) -> bool:
        match self.status:
            case RetentionDraftStatus.DRAFT:
                return next_ == RetentionDraftStatus.PENDING or next_ == RetentionDraftStatus.SUSPENDED
            case RetentionDraftStatus.PENDING:
                match next_:
                    case RetentionDraftStatus.ACTIVE | RetentionDraftStatus.SUSPENDED:
                        return True
                return False
            case RetentionDraftStatus.ACTIVE:
                match next_:
                    case RetentionDraftStatus.SUSPENDED | RetentionDraftStatus.CLOSED:
                        return True
                return False
            case RetentionDraftStatus.SUSPENDED:
                match next_:
                    case RetentionDraftStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: RetentionDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"retention draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def projected_load(self) -> float:
        return round(self.budget * self.score, 2)

    def copy(self) -> RetentionDraft:
        return RetentionDraft(
            code=self.code,
            label=self.label,
            budget=self.budget,
            channel=self.channel,
            grace_days=self.grace_days,
            duration_minutes=self.duration_minutes,
            score=self.score,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_retention_draft(code: str, label: str) -> RetentionDraft:
    """Starts a retention draft in status draft."""
    return RetentionDraft(
        code=code,
        label=label,
        budget=0.0,
        channel="",
        grace_days=0,
        duration_minutes=0,
        score=0.0,
        country="",
        status=RetentionDraftStatus.DRAFT,
    )


class RetentionDraftRule(Protocol):
    """A rule a retention draft must pass. Check returns its problems, or none."""

    def check(self, item: RetentionDraft) -> list[str]: ...


@dataclass
class RetentionDraftBudgetRangeRule:
    min: float
    max: float

    def check(self, item: RetentionDraft) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class RetentionDraftCodeLengthRule:
    max_length: int

    def check(self, item: RetentionDraft) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RetentionDraftRequiredChannelRule:
    message: str

    def check(self, item: RetentionDraft) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class RetentionDraftValidator:
    """Runs every rule of a retention draft."""

    rules: list[RetentionDraftRule]

    def validate(self, item: RetentionDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RetentionDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RetentionDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_retention_draft_validator() -> RetentionDraftValidator:
    return RetentionDraftValidator(
        rules=[RetentionDraftBudgetRangeRule(min=6.2, max=2726.7), RetentionDraftCodeLengthRule(max_length=3600), RetentionDraftRequiredChannelRule(message="retention draft needs a value")],
    )


class RetentionDraftStore(Protocol):
    """Keeps retention drafts by code."""

    def find(self, code: str) -> RetentionDraft | None: ...

    def save(self, item: RetentionDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RetentionDraft]: ...


@dataclass
class MemoryRetentionDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RetentionDraft]
    order: list[str]

    def find(self, code: str) -> RetentionDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RetentionDraft) -> None:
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

    def list(self) -> list[RetentionDraft]:
        out: list[RetentionDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_retention_draft_store() -> RetentionDraftStore:
    return MemoryRetentionDraftStore(items={}, order=[])


@dataclass
class CachedRetentionDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRetentionDraftStore
    entries: dict[str, RetentionDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RetentionDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RetentionDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RetentionDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RetentionDraft]:
        return self.inner.list()


def new_cached_retention_draft_store(
    inner: MemoryRetentionDraftStore,
    ttl: int,
    clock: Clock,
) -> RetentionDraftStore:
    return CachedRetentionDraftStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RetentionDraftQuery:
    """Selects retention drafts. Empty fields match all."""

    channel: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: RetentionDraft) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RetentionDraft]) -> list[RetentionDraft]:
        matched: list[RetentionDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_retention_drafts(store: RetentionDraftStore, query: RetentionDraftQuery) -> list[RetentionDraft]:
    return query.apply(store.list())


class RetentionDraftAdjuster(Protocol):
    """One step of the retention draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RetentionDraft, value: float) -> float: ...


@dataclass
class TieredRetentionDraftAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RetentionDraft, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumRetentionDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RetentionDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedRetentionDraftAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RetentionDraft, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RetentionDraftBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: RetentionDraft, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class RetentionDraftEngine:
    """Runs the retention draft steps in order and keeps a trace of each."""

    steps: list[RetentionDraftAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RetentionDraft) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RetentionDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_retention_draft_engine(flags: Registry) -> RetentionDraftEngine:
    return RetentionDraftEngine(
        steps=[TieredRetentionDraftAdjuster(bounds=[4587.0, 6020.0], rates=[0.88, 0.97]), MinimumRetentionDraftAdjuster(minimum=28.2), FlaggedRetentionDraftAdjuster(flags=flags, flag="retention-draft-legacy", percent=2.3), RetentionDraftBudgetOffsetAdjuster(weight=0.2)],
        trace=[],
        floor=2.1,
        ceiling=14926.3,
    )


@dataclass
class RetentionDraftDesk:
    """Moves retention drafts through their life cycle and keeps a journal of what it did."""

    store: RetentionDraftStore
    validator: RetentionDraftValidator
    clock: Clock
    journal: list[str]
    engine: RetentionDraftEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"retention draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(RetentionDraftStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"retention draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RetentionDraftStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"retention draft {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_retention_draft_desk(store: RetentionDraftStore, clock: Clock, flags: Registry) -> RetentionDraftDesk:
    return RetentionDraftDesk(
        store=store,
        validator=default_retention_draft_validator(),
        clock=clock,
        journal=[],
        engine=default_retention_draft_engine(flags),
    )


def retention_draft_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 28934.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 28934.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_retention_draft_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
