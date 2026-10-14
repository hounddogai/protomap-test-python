"""Fallback replay entries: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class FallbackReplayEntryStatus(StrEnum):
    """Where a fallback replay entry is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class FallbackReplayEntry:
    """One fallback replay entry, with what the planners need to act on it."""

    code: str
    title: str
    timezone: str
    approved: bool
    attributes: dict[str, str]
    quantity: int
    status: FallbackReplayEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackReplayEntryStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: FallbackReplayEntryStatus) -> bool:
        match self.status:
            case FallbackReplayEntryStatus.IDLE:
                match next_:
                    case FallbackReplayEntryStatus.WARMING:
                        return True
                return False
            case FallbackReplayEntryStatus.WARMING:
                return next_ == FallbackReplayEntryStatus.STOPPED
            case FallbackReplayEntryStatus.READY:
                match next_:
                    case FallbackReplayEntryStatus.DRAINING | FallbackReplayEntryStatus.STOPPED:
                        return True
                return False
            case FallbackReplayEntryStatus.DRAINING:
                match next_:
                    case FallbackReplayEntryStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackReplayEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback replay entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> FallbackReplayEntry:
        return FallbackReplayEntry(
            code=self.code,
            title=self.title,
            timezone=self.timezone,
            approved=self.approved,
            attributes=self.attributes,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_fallback_replay_entry(code: str, title: str) -> FallbackReplayEntry:
    """Starts a fallback replay entry in status idle."""
    return FallbackReplayEntry(
        code=code,
        title=title,
        timezone="",
        approved=False,
        attributes={},
        quantity=0,
        status=FallbackReplayEntryStatus.IDLE,
    )


class FallbackReplayEntryRule(Protocol):
    """A rule a fallback replay entry must pass. Check returns its problems, or none."""

    def check(self, item: FallbackReplayEntry) -> list[str]: ...


@dataclass
class FallbackReplayEntryApprovedGuardRule:
    limit: int

    def check(self, item: FallbackReplayEntry) -> list[str]:
        if item.approved and item.quantity > self.limit:
            return [f"quantity {item.quantity} exceeds {self.limit} while approved"]
        return []


@dataclass
class FallbackReplayEntryTitleLengthRule:
    max_length: int

    def check(self, item: FallbackReplayEntry) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackReplayEntryQuantityRangeRule:
    min: int
    max: int

    def check(self, item: FallbackReplayEntry) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackReplayEntryRequiredTitleRule:
    message: str

    def check(self, item: FallbackReplayEntry) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackReplayEntryRequiredTimezoneRule:
    message: str

    def check(self, item: FallbackReplayEntry) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackReplayEntryCodePrefixRule:
    prefix: str

    def check(self, item: FallbackReplayEntry) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackReplayEntryValidator:
    """Runs every rule of a fallback replay entry."""

    rules: list[FallbackReplayEntryRule]

    def validate(self, item: FallbackReplayEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackReplayEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackReplayEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_replay_entry_validator() -> FallbackReplayEntryValidator:
    return FallbackReplayEntryValidator(
        rules=[FallbackReplayEntryApprovedGuardRule(limit=32), FallbackReplayEntryTitleLengthRule(max_length=86400), FallbackReplayEntryQuantityRangeRule(min=120, max=3600), FallbackReplayEntryRequiredTitleRule(message="fallback replay entry needs this field"), FallbackReplayEntryRequiredTimezoneRule(message="fallback replay entry needs this field"), FallbackReplayEntryCodePrefixRule(prefix="REF")],
    )


class FallbackReplayEntryStore(Protocol):
    """Keeps fallback replay entries by code."""

    def find(self, code: str) -> FallbackReplayEntry | None: ...

    def save(self, item: FallbackReplayEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackReplayEntry]: ...


@dataclass
class MemoryFallbackReplayEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackReplayEntry]
    order: list[str]

    def find(self, code: str) -> FallbackReplayEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackReplayEntry) -> None:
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

    def list(self) -> list[FallbackReplayEntry]:
        out: list[FallbackReplayEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_replay_entry_store() -> FallbackReplayEntryStore:
    return MemoryFallbackReplayEntryStore(items={}, order=[])


@dataclass
class CachedFallbackReplayEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackReplayEntryStore
    entries: dict[str, FallbackReplayEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackReplayEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackReplayEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackReplayEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackReplayEntry]:
        return self.inner.list()


def new_cached_fallback_replay_entry_store(
    inner: MemoryFallbackReplayEntryStore,
    ttl: int,
    clock: Clock,
) -> FallbackReplayEntryStore:
    return CachedFallbackReplayEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackReplayEntryQuery:
    """Selects fallback replay entries. Empty fields match all."""

    title: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackReplayEntry) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackReplayEntry]) -> list[FallbackReplayEntry]:
        matched: list[FallbackReplayEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_replay_entries(
    store: FallbackReplayEntryStore,
    query: FallbackReplayEntryQuery,
) -> list[FallbackReplayEntry]:
    return query.apply(store.list())


@dataclass
class FallbackReplayEntryView:
    """How screens and exports show a fallback replay entry."""

    code: str
    title_text: str
    timezone_text: str
    approved: str
    quantity_text: str
    status_label: str


def to_fallback_replay_entry_view(item: FallbackReplayEntry) -> FallbackReplayEntryView:
    return FallbackReplayEntryView(
        code=item.code,
        title_text=item.title,
        timezone_text=item.timezone,
        approved=f"{item.approved}",
        quantity_text=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_replay_entry_views(items: list[FallbackReplayEntry]) -> list[FallbackReplayEntryView]:
    views: list[FallbackReplayEntryView] = []
    for item in items:
        views.append(to_fallback_replay_entry_view(item))
    return views


def sum_fallback_replay_entry_view(view: FallbackReplayEntryView) -> float:
    parsed_quantity = int(view.quantity_text)
    return float(parsed_quantity)


@dataclass
class FallbackReplayEntryWorkflow:
    """Moves fallback replay entries through their life cycle and keeps a journal of what it did."""

    store: FallbackReplayEntryStore
    validator: FallbackReplayEntryValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback replay entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackReplayEntryStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback replay entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackReplayEntryStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_fallback_replay_entry_workflow(
    store: FallbackReplayEntryStore,
    clock: Clock,
) -> FallbackReplayEntryWorkflow:
    return FallbackReplayEntryWorkflow(
        store=store,
        validator=default_fallback_replay_entry_validator(),
        clock=clock,
        journal=[],
    )


def fallback_replay_entry_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def normalize_fallback_replay_entry_code(code: str) -> str:
    """Puts a fallback replay entry code in its canonical FRE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FRE-"):
        return clean
    return f"FRE-{clean.replace(' ', '-')}"


def probe_fallback_replay_entry() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-replay-entry")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_fallback_replay_entry(score: float) -> str:
    """Names the band a fallback replay entry score falls in."""
    if score < 60.6:
        return "watch"
    if score < 90.6:
        return "high"
    return "minimal"
