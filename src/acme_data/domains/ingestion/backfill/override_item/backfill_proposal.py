"""Backfill proposals: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class BackfillProposalStatus(StrEnum):
    """Where a backfill proposal is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class BackfillProposal:
    """A backfill proposal as the backfill team keeps it."""

    code: str
    title: str
    rate: float
    name: str
    threshold: float
    status: BackfillProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BackfillProposalStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: BackfillProposalStatus) -> bool:
        match self.status:
            case BackfillProposalStatus.DRAFT:
                return next_ == BackfillProposalStatus.PENDING or next_ == BackfillProposalStatus.ACTIVE
            case BackfillProposalStatus.PENDING:
                match next_:
                    case BackfillProposalStatus.CLOSED:
                        return True
                return False
            case BackfillProposalStatus.ACTIVE:
                return next_ == BackfillProposalStatus.SUSPENDED
            case BackfillProposalStatus.SUSPENDED:
                match next_:
                    case BackfillProposalStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: BackfillProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"backfill proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def adjusted_value(self) -> float:
        return round(self.rate + self.threshold, 2)

    def copy(self) -> BackfillProposal:
        return BackfillProposal(
            code=self.code,
            title=self.title,
            rate=self.rate,
            name=self.name,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_backfill_proposal(code: str, title: str) -> BackfillProposal:
    """Starts a backfill proposal in status draft."""
    return BackfillProposal(
        code=code,
        title=title,
        rate=0.0,
        name="",
        threshold=0.0,
        status=BackfillProposalStatus.DRAFT,
    )


class BackfillProposalRule(Protocol):
    """A rule a backfill proposal must pass. Check returns its problems, or none."""

    def check(self, item: BackfillProposal) -> list[str]: ...


@dataclass
class BackfillProposalNameLengthRule:
    max_length: int

    def check(self, item: BackfillProposal) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BackfillProposalCodePrefixRule:
    prefix: str

    def check(self, item: BackfillProposal) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BackfillProposalRequiredTitleRule:
    message: str

    def check(self, item: BackfillProposal) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class BackfillProposalTitleLengthRule:
    max_length: int

    def check(self, item: BackfillProposal) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BackfillProposalValidator:
    """Runs every rule of a backfill proposal."""

    rules: list[BackfillProposalRule]

    def validate(self, item: BackfillProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BackfillProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BackfillProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_backfill_proposal_validator() -> BackfillProposalValidator:
    return BackfillProposalValidator(
        rules=[BackfillProposalNameLengthRule(max_length=120), BackfillProposalCodePrefixRule(prefix="Q"), BackfillProposalRequiredTitleRule(message="backfill proposal needs an entry"), BackfillProposalTitleLengthRule(max_length=120)],
    )


class BackfillProposalStore(Protocol):
    """Keeps backfill proposals by code."""

    def find(self, code: str) -> BackfillProposal | None: ...

    def save(self, item: BackfillProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BackfillProposal]: ...


@dataclass
class MemoryBackfillProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BackfillProposal]
    order: list[str]

    def find(self, code: str) -> BackfillProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BackfillProposal) -> None:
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

    def list(self) -> list[BackfillProposal]:
        out: list[BackfillProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_backfill_proposal_store() -> BackfillProposalStore:
    return MemoryBackfillProposalStore(items={}, order=[])


@dataclass
class CachedBackfillProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBackfillProposalStore
    entries: dict[str, BackfillProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BackfillProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BackfillProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BackfillProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BackfillProposal]:
        return self.inner.list()


def new_cached_backfill_proposal_store(
    inner: MemoryBackfillProposalStore,
    ttl: int,
    clock: Clock,
) -> BackfillProposalStore:
    return CachedBackfillProposalStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BackfillProposalQuery:
    """Selects backfill proposals. Empty fields match all."""

    title: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: BackfillProposal) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BackfillProposal]) -> list[BackfillProposal]:
        matched: list[BackfillProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_backfill_proposals(store: BackfillProposalStore, query: BackfillProposalQuery) -> list[BackfillProposal]:
    return query.apply(store.list())


class BackfillProposalModifier(Protocol):
    """One step of the backfill proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BackfillProposal, value: float) -> float: ...


@dataclass
class BackfillProposalRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: BackfillProposal, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class FlaggedBackfillProposalAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BackfillProposal, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapBackfillProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BackfillProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingBackfillProposalAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BackfillProposal, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class BackfillProposalEngine:
    """Runs the backfill proposal steps in order and keeps a trace of each."""

    steps: list[BackfillProposalModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: BackfillProposal) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[BackfillProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_backfill_proposal_engine(flags: Registry) -> BackfillProposalEngine:
    return BackfillProposalEngine(
        steps=[BackfillProposalRateOffsetAdjuster(weight=0.63), FlaggedBackfillProposalAdjuster(flags=flags, flag="backfill-proposal-legacy", percent=0.7), CapBackfillProposalAdjuster(cap=37363.0), RoundingBackfillProposalAdjuster(step=0.25)],
        trace=[],
        floor=1.3,
        ceiling=93460.4,
    )


@dataclass
class BackfillProposalDesk:
    """Moves backfill proposals through their life cycle and keeps a journal of what it did."""

    store: BackfillProposalStore
    validator: BackfillProposalValidator
    clock: Clock
    journal: list[str]
    engine: BackfillProposalEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"backfill proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(BackfillProposalStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"backfill proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BackfillProposalStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"backfill proposal {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_backfill_proposal_desk(store: BackfillProposalStore, clock: Clock, flags: Registry) -> BackfillProposalDesk:
    return BackfillProposalDesk(
        store=store,
        validator=default_backfill_proposal_validator(),
        clock=clock,
        journal=[],
        engine=default_backfill_proposal_engine(flags),
    )


def normalize_backfill_proposal_code(code: str) -> str:
    """Puts a backfill proposal code in its canonical BP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BP-"):
        return clean
    return f"BP-{clean.replace(' ', '-')}"


def backfill_proposal_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.38
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def backfill_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 13979.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 13979.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_backfill_proposal() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("backfill-proposal")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
