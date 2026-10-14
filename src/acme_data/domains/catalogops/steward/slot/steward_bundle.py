"""Steward bundles: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class StewardBundleStatus(StrEnum):
    """Where a steward bundle is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class StewardBundle:
    """One steward bundle, with what the planners need to act on it."""

    code: str
    title: str
    attributes: dict[str, str]
    starts_at: int
    contact_email: str
    revision: int
    threshold: float
    status: StewardBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StewardBundleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: StewardBundleStatus) -> bool:
        match self.status:
            case StewardBundleStatus.NEW:
                return next_ == StewardBundleStatus.FAILED
            case StewardBundleStatus.QUEUED:
                return next_ == StewardBundleStatus.DONE
            case StewardBundleStatus.RUNNING:
                match next_:
                    case StewardBundleStatus.DONE | StewardBundleStatus.FAILED:
                        return True
                return False
            case StewardBundleStatus.DONE:
                return next_ == StewardBundleStatus.FAILED
        return False

    def move_to(self, next_: StewardBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"steward bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_total(self) -> float:
        return round(float(self.starts_at) - float(self.revision), 2)

    def copy(self) -> StewardBundle:
        return StewardBundle(
            code=self.code,
            title=self.title,
            attributes=self.attributes,
            starts_at=self.starts_at,
            contact_email=self.contact_email,
            revision=self.revision,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_steward_bundle(code: str, title: str) -> StewardBundle:
    """Starts a steward bundle in status new."""
    return StewardBundle(
        code=code,
        title=title,
        attributes={},
        starts_at=0,
        contact_email="",
        revision=0,
        threshold=0.0,
        status=StewardBundleStatus.NEW,
    )


class StewardBundleRule(Protocol):
    """A rule a steward bundle must pass. Check returns its problems, or none."""

    def check(self, item: StewardBundle) -> list[str]: ...


@dataclass
class StewardBundleThresholdRangeRule:
    min: float
    max: float

    def check(self, item: StewardBundle) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StewardBundleCodePrefixRule:
    prefix: str

    def check(self, item: StewardBundle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StewardBundleRequiredContactEmailRule:
    message: str

    def check(self, item: StewardBundle) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class StewardBundleRevisionRangeRule:
    min: int
    max: int

    def check(self, item: StewardBundle) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class StewardBundleStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: StewardBundle) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StewardBundleValidator:
    """Runs every rule of a steward bundle."""

    rules: list[StewardBundleRule]

    def validate(self, item: StewardBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StewardBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StewardBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_steward_bundle_validator() -> StewardBundleValidator:
    return StewardBundleValidator(
        rules=[StewardBundleThresholdRangeRule(min=6.5, max=1311.8), StewardBundleCodePrefixRule(prefix="ACM"), StewardBundleRequiredContactEmailRule(message="steward bundle needs a value"), StewardBundleRevisionRangeRule(min=16, max=255), StewardBundleStartsAtRangeRule(min=64, max=255)],
    )


class StewardBundleStore(Protocol):
    """Keeps steward bundles by code."""

    def find(self, code: str) -> StewardBundle | None: ...

    def save(self, item: StewardBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StewardBundle]: ...


@dataclass
class MemoryStewardBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StewardBundle]
    order: list[str]

    def find(self, code: str) -> StewardBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StewardBundle) -> None:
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

    def list(self) -> list[StewardBundle]:
        out: list[StewardBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_steward_bundle_store() -> StewardBundleStore:
    return MemoryStewardBundleStore(items={}, order=[])


@dataclass
class CachedStewardBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStewardBundleStore
    entries: dict[str, StewardBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StewardBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StewardBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StewardBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StewardBundle]:
        return self.inner.list()


def new_cached_steward_bundle_store(inner: MemoryStewardBundleStore, ttl: int, clock: Clock) -> StewardBundleStore:
    return CachedStewardBundleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StewardBundleQuery:
    """Selects steward bundles. Empty fields match all."""

    title: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: StewardBundle) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StewardBundle]) -> list[StewardBundle]:
        matched: list[StewardBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_steward_bundles(store: StewardBundleStore, query: StewardBundleQuery) -> list[StewardBundle]:
    return query.apply(store.list())


@dataclass
class StewardBundleDesk:
    """Moves steward bundles through their life cycle and keeps a journal of what it did."""

    store: StewardBundleStore
    validator: StewardBundleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"steward bundle {code} not found")
        self.validator.require_valid(item)
        item.move_to(StewardBundleStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"steward bundle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StewardBundleStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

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


def new_steward_bundle_desk(store: StewardBundleStore, clock: Clock) -> StewardBundleDesk:
    return StewardBundleDesk(store=store, validator=default_steward_bundle_validator(), clock=clock, journal=[])


def probe_steward_bundle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("steward-bundle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_steward_bundle_code(code: str) -> str:
    """Puts a steward bundle code in its canonical SB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SB-"):
        return clean
    return f"SB-{clean.replace(' ', '-')}"


def steward_bundle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 71148.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 71148.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_steward_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
