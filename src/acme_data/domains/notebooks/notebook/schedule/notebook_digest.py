"""Notebook digests: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class NotebookDigestStatus(StrEnum):
    """Where a notebook digest is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class NotebookDigest:
    """A notebook digest as the notebook team keeps it."""

    code: str
    label: str
    column: str
    capacity: int
    weight: float
    score: float
    name: str
    visible: bool
    expires_at: int
    status: NotebookDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case NotebookDigestStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: NotebookDigestStatus) -> bool:
        match self.status:
            case NotebookDigestStatus.DRAFT:
                return next_ == NotebookDigestStatus.CLOSED
            case NotebookDigestStatus.PENDING:
                return next_ == NotebookDigestStatus.CLOSED
            case NotebookDigestStatus.ACTIVE:
                match next_:
                    case NotebookDigestStatus.SUSPENDED | NotebookDigestStatus.CLOSED:
                        return True
                return False
            case NotebookDigestStatus.SUSPENDED:
                return next_ == NotebookDigestStatus.CLOSED
        return False

    def move_to(self, next_: NotebookDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"notebook digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_volume(self) -> float:
        return round(float(self.capacity) - float(self.expires_at), 2)

    def copy(self) -> NotebookDigest:
        return NotebookDigest(
            code=self.code,
            label=self.label,
            column=self.column,
            capacity=self.capacity,
            weight=self.weight,
            score=self.score,
            name=self.name,
            visible=self.visible,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_notebook_digest(code: str, label: str) -> NotebookDigest:
    """Starts a notebook digest in status draft."""
    return NotebookDigest(
        code=code,
        label=label,
        column="",
        capacity=0,
        weight=0.0,
        score=0.0,
        name="",
        visible=False,
        expires_at=0,
        status=NotebookDigestStatus.DRAFT,
    )


class NotebookDigestRule(Protocol):
    """A rule a notebook digest must pass. Check returns its problems, or none."""

    def check(self, item: NotebookDigest) -> list[str]: ...


@dataclass
class NotebookDigestVisibleGuardRule:
    limit: int

    def check(self, item: NotebookDigest) -> list[str]:
        if item.visible and item.capacity > self.limit:
            return [f"capacity {item.capacity} exceeds {self.limit} while visible"]
        return []


@dataclass
class NotebookDigestNameLengthRule:
    max_length: int

    def check(self, item: NotebookDigest) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class NotebookDigestRequiredNameRule:
    message: str

    def check(self, item: NotebookDigest) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class NotebookDigestCodeLengthRule:
    max_length: int

    def check(self, item: NotebookDigest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class NotebookDigestValidator:
    """Runs every rule of a notebook digest."""

    rules: list[NotebookDigestRule]

    def validate(self, item: NotebookDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: NotebookDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[NotebookDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_notebook_digest_validator() -> NotebookDigestValidator:
    return NotebookDigestValidator(
        rules=[NotebookDigestVisibleGuardRule(limit=3600), NotebookDigestNameLengthRule(max_length=32), NotebookDigestRequiredNameRule(message="notebook digest needs this field"), NotebookDigestCodeLengthRule(max_length=16)],
    )


class NotebookDigestStore(Protocol):
    """Keeps notebook digests by code."""

    def find(self, code: str) -> NotebookDigest | None: ...

    def save(self, item: NotebookDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[NotebookDigest]: ...


@dataclass
class MemoryNotebookDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, NotebookDigest]
    order: list[str]

    def find(self, code: str) -> NotebookDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: NotebookDigest) -> None:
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

    def list(self) -> list[NotebookDigest]:
        out: list[NotebookDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_notebook_digest_store() -> NotebookDigestStore:
    return MemoryNotebookDigestStore(items={}, order=[])


@dataclass
class CachedNotebookDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryNotebookDigestStore
    entries: dict[str, NotebookDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> NotebookDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> NotebookDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: NotebookDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[NotebookDigest]:
        return self.inner.list()


def new_cached_notebook_digest_store(
    inner: MemoryNotebookDigestStore,
    ttl: int,
    clock: Clock,
) -> NotebookDigestStore:
    return CachedNotebookDigestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class NotebookDigestQuery:
    """Selects notebook digests. Empty fields match all."""

    label: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: NotebookDigest) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[NotebookDigest]) -> list[NotebookDigest]:
        matched: list[NotebookDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_notebook_digests(store: NotebookDigestStore, query: NotebookDigestQuery) -> list[NotebookDigest]:
    return query.apply(store.list())


class NotebookDigestModifier(Protocol):
    """One step of the notebook digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: NotebookDigest, value: float) -> float: ...


@dataclass
class NotebookDigestScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: NotebookDigest, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class RoundingNotebookDigestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: NotebookDigest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedNotebookDigestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: NotebookDigest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapNotebookDigestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: NotebookDigest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LabelNotebookDigestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: NotebookDigest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentNotebookDigestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: NotebookDigest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NotebookDigestEngine:
    """Runs the notebook digest steps in order and keeps a trace of each."""

    steps: list[NotebookDigestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: NotebookDigest) -> float:
        current = item.weighted_volume()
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

    def evaluate_all(self, items: list[NotebookDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_notebook_digest_engine(flags: Registry) -> NotebookDigestEngine:
    return NotebookDigestEngine(
        steps=[NotebookDigestScoreOffsetAdjuster(weight=1.28), RoundingNotebookDigestAdjuster(step=0.25), FlaggedNotebookDigestAdjuster(flags=flags, flag="notebook-digest-fallback", percent=6.1), CapNotebookDigestAdjuster(cap=32137.0), LabelNotebookDigestAdjuster(factors={"retail": 0.95, "south": 0.92, "east": 1.35}), PercentNotebookDigestAdjuster(percent=15.4)],
        trace=[],
        floor=2.6,
        ceiling=60412.1,
    )


@dataclass
class NotebookDigestReport:
    """Totals of notebook digests by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_notebook_digest_report(title: str, items: list[NotebookDigest], clock: Clock) -> NotebookDigestReport:
    groups: dict[str, list[NotebookDigest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[NotebookDigest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_volume()), 2)
        counts[key] = len(members)
    return NotebookDigestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class NotebookDigestManager:
    """Moves notebook digests through their life cycle and keeps a journal of what it did."""

    store: NotebookDigestStore
    validator: NotebookDigestValidator
    clock: Clock
    journal: list[str]
    engine: NotebookDigestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook digest {code} not found")
        self.validator.require_valid(item)
        item.move_to(NotebookDigestStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook digest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(NotebookDigestStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook digest {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_notebook_digest_manager(store: NotebookDigestStore, clock: Clock, flags: Registry) -> NotebookDigestManager:
    return NotebookDigestManager(
        store=store,
        validator=default_notebook_digest_validator(),
        clock=clock,
        journal=[],
        engine=default_notebook_digest_engine(flags),
    )


def notebook_digest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def notebook_digest_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def probe_notebook_digest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("notebook-digest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_notebook_digest_code(code: str) -> str:
    """Puts a notebook digest code in its canonical ND- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ND-"):
        return clean
    return f"ND-{clean.replace(' ', '-')}"
