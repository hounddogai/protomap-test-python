"""Tiered retention drafts: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class TieredRetentionDraftStatus(StrEnum):
    """Where a tiered retention draft is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class TieredRetentionDraft:
    """One tiered retention draft, with what the planners need to act on it."""

    code: str
    title: str
    revision: int
    approved: bool
    category: str
    status: TieredRetentionDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredRetentionDraftStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: TieredRetentionDraftStatus) -> bool:
        match self.status:
            case TieredRetentionDraftStatus.IDLE:
                return next_ == TieredRetentionDraftStatus.WARMING
            case TieredRetentionDraftStatus.WARMING:
                match next_:
                    case TieredRetentionDraftStatus.READY:
                        return True
                return False
            case TieredRetentionDraftStatus.READY:
                return next_ == TieredRetentionDraftStatus.STOPPED
            case TieredRetentionDraftStatus.DRAINING:
                return next_ == TieredRetentionDraftStatus.STOPPED
        return False

    def move_to(self, next_: TieredRetentionDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered retention draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def measured_value(self) -> float:
        return float(self.revision)

    def copy(self) -> TieredRetentionDraft:
        return TieredRetentionDraft(
            code=self.code,
            title=self.title,
            revision=self.revision,
            approved=self.approved,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_tiered_retention_draft(code: str, title: str) -> TieredRetentionDraft:
    """Starts a tiered retention draft in status idle."""
    return TieredRetentionDraft(
        code=code,
        title=title,
        revision=0,
        approved=False,
        category="",
        status=TieredRetentionDraftStatus.IDLE,
    )


class TieredRetentionDraftRule(Protocol):
    """A rule a tiered retention draft must pass. Check returns its problems, or none."""

    def check(self, item: TieredRetentionDraft) -> list[str]: ...


@dataclass
class TieredRetentionDraftCodePrefixRule:
    prefix: str

    def check(self, item: TieredRetentionDraft) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredRetentionDraftCodeLengthRule:
    max_length: int

    def check(self, item: TieredRetentionDraft) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredRetentionDraftTitleLengthRule:
    max_length: int

    def check(self, item: TieredRetentionDraft) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredRetentionDraftCategoryLengthRule:
    max_length: int

    def check(self, item: TieredRetentionDraft) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredRetentionDraftRevisionRangeRule:
    min: int
    max: int

    def check(self, item: TieredRetentionDraft) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredRetentionDraftValidator:
    """Runs every rule of a tiered retention draft."""

    rules: list[TieredRetentionDraftRule]

    def validate(self, item: TieredRetentionDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredRetentionDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredRetentionDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_retention_draft_validator() -> TieredRetentionDraftValidator:
    return TieredRetentionDraftValidator(
        rules=[TieredRetentionDraftCodePrefixRule(prefix="OPS"), TieredRetentionDraftCodeLengthRule(max_length=120), TieredRetentionDraftTitleLengthRule(max_length=16), TieredRetentionDraftCategoryLengthRule(max_length=1000), TieredRetentionDraftRevisionRangeRule(min=64, max=120)],
    )


class TieredRetentionDraftStore(Protocol):
    """Keeps tiered retention drafts by code."""

    def find(self, code: str) -> TieredRetentionDraft | None: ...

    def save(self, item: TieredRetentionDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredRetentionDraft]: ...


@dataclass
class MemoryTieredRetentionDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredRetentionDraft]
    order: list[str]

    def find(self, code: str) -> TieredRetentionDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredRetentionDraft) -> None:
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

    def list(self) -> list[TieredRetentionDraft]:
        out: list[TieredRetentionDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_retention_draft_store() -> TieredRetentionDraftStore:
    return MemoryTieredRetentionDraftStore(items={}, order=[])


@dataclass
class CachedTieredRetentionDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredRetentionDraftStore
    entries: dict[str, TieredRetentionDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredRetentionDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredRetentionDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredRetentionDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredRetentionDraft]:
        return self.inner.list()


def new_cached_tiered_retention_draft_store(
    inner: MemoryTieredRetentionDraftStore,
    ttl: int,
    clock: Clock,
) -> TieredRetentionDraftStore:
    return CachedTieredRetentionDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredRetentionDraftQuery:
    """Selects tiered retention drafts. Empty fields match all."""

    category: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredRetentionDraft) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredRetentionDraft]) -> list[TieredRetentionDraft]:
        matched: list[TieredRetentionDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_retention_drafts(
    store: TieredRetentionDraftStore,
    query: TieredRetentionDraftQuery,
) -> list[TieredRetentionDraft]:
    return query.apply(store.list())


class TieredRetentionDraftAdjuster(Protocol):
    """One step of the tiered retention draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredRetentionDraft, value: float) -> float: ...


@dataclass
class PercentTieredRetentionDraftAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredRetentionDraft, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredTieredRetentionDraftAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredRetentionDraft, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumTieredRetentionDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredRetentionDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CategoryTieredRetentionDraftAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: TieredRetentionDraft, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedTieredRetentionDraftAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredRetentionDraft, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapTieredRetentionDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredRetentionDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredRetentionDraftEngine:
    """Runs the tiered retention draft steps in order and keeps a trace of each."""

    steps: list[TieredRetentionDraftAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: TieredRetentionDraft) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredRetentionDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_tiered_retention_draft_engine(flags: Registry) -> TieredRetentionDraftEngine:
    return TieredRetentionDraftEngine(
        steps=[PercentTieredRetentionDraftAdjuster(percent=0.4), TieredTieredRetentionDraftAdjuster(bounds=[2695.0, 4030.0], rates=[0.9, 0.97]), MinimumTieredRetentionDraftAdjuster(minimum=46.3), CategoryTieredRetentionDraftAdjuster(factors={"retail": 0.72}), FlaggedTieredRetentionDraftAdjuster(flags=flags, flag="tiered-retention-draft-fallback", percent=4.5), CapTieredRetentionDraftAdjuster(cap=39218.0)],
        trace=[],
        floor=0.7,
        ceiling=9066.0,
    )


@dataclass
class TieredRetentionDraftCoordinator:
    """Moves tiered retention drafts through their life cycle and keeps a journal of what it did."""

    store: TieredRetentionDraftStore
    validator: TieredRetentionDraftValidator
    clock: Clock
    journal: list[str]
    engine: TieredRetentionDraftEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered retention draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredRetentionDraftStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered retention draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredRetentionDraftStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered retention draft {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_tiered_retention_draft_coordinator(
    store: TieredRetentionDraftStore,
    clock: Clock,
    flags: Registry,
) -> TieredRetentionDraftCoordinator:
    return TieredRetentionDraftCoordinator(
        store=store,
        validator=default_tiered_retention_draft_validator(),
        clock=clock,
        journal=[],
        engine=default_tiered_retention_draft_engine(flags),
    )


def tiered_retention_draft_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def tiered_retention_draft_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 75283.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 75283.0:
            break
        spent += amount
        accepted += 1
    return accepted
