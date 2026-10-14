"""Scheduled replay bundles: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class ScheduledReplayBundleStatus(StrEnum):
    """Where a scheduled replay bundle is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ScheduledReplayBundle:
    """A scheduled replay bundle. Its code is unique within a tenant."""

    code: str
    name: str
    accuracy: float
    weight: float
    maximum: float
    status: ScheduledReplayBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledReplayBundleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledReplayBundleStatus) -> bool:
        match self.status:
            case ScheduledReplayBundleStatus.REQUESTED:
                return next_ == ScheduledReplayBundleStatus.GRANTED or next_ == ScheduledReplayBundleStatus.REVOKED
            case ScheduledReplayBundleStatus.GRANTED:
                return next_ == ScheduledReplayBundleStatus.REVOKED or next_ == ScheduledReplayBundleStatus.EXPIRED
            case ScheduledReplayBundleStatus.REVOKED:
                match next_:
                    case ScheduledReplayBundleStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledReplayBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled replay bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def effective_total(self) -> float:
        return round(self.weight - self.accuracy, 2)

    def copy(self) -> ScheduledReplayBundle:
        return ScheduledReplayBundle(
            code=self.code,
            name=self.name,
            accuracy=self.accuracy,
            weight=self.weight,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_scheduled_replay_bundle(code: str, name: str) -> ScheduledReplayBundle:
    """Starts a scheduled replay bundle in status requested."""
    return ScheduledReplayBundle(
        code=code,
        name=name,
        accuracy=0.0,
        weight=0.0,
        maximum=0.0,
        status=ScheduledReplayBundleStatus.REQUESTED,
    )


class ScheduledReplayBundleRule(Protocol):
    """A rule a scheduled replay bundle must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledReplayBundle) -> list[str]: ...


@dataclass
class ScheduledReplayBundleCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledReplayBundle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledReplayBundleAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledReplayBundle) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledReplayBundleRequiredNameRule:
    message: str

    def check(self, item: ScheduledReplayBundle) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledReplayBundleCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledReplayBundle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledReplayBundleValidator:
    """Runs every rule of a scheduled replay bundle."""

    rules: list[ScheduledReplayBundleRule]

    def validate(self, item: ScheduledReplayBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledReplayBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledReplayBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_replay_bundle_validator() -> ScheduledReplayBundleValidator:
    return ScheduledReplayBundleValidator(
        rules=[ScheduledReplayBundleCodeLengthRule(max_length=255), ScheduledReplayBundleAccuracyRangeRule(min=9.3, max=4963.8), ScheduledReplayBundleRequiredNameRule(message="scheduled replay bundle needs a value"), ScheduledReplayBundleCodePrefixRule(prefix="OPS")],
    )


class ScheduledReplayBundleStore(Protocol):
    """Keeps scheduled replay bundles by code."""

    def find(self, code: str) -> ScheduledReplayBundle | None: ...

    def save(self, item: ScheduledReplayBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledReplayBundle]: ...


@dataclass
class MemoryScheduledReplayBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledReplayBundle]
    order: list[str]

    def find(self, code: str) -> ScheduledReplayBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledReplayBundle) -> None:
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

    def list(self) -> list[ScheduledReplayBundle]:
        out: list[ScheduledReplayBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_replay_bundle_store() -> ScheduledReplayBundleStore:
    return MemoryScheduledReplayBundleStore(items={}, order=[])


@dataclass
class CachedScheduledReplayBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledReplayBundleStore
    entries: dict[str, ScheduledReplayBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledReplayBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledReplayBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledReplayBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledReplayBundle]:
        return self.inner.list()


def new_cached_scheduled_replay_bundle_store(
    inner: MemoryScheduledReplayBundleStore,
    ttl: int,
    clock: Clock,
) -> ScheduledReplayBundleStore:
    return CachedScheduledReplayBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledReplayBundleQuery:
    """Selects scheduled replay bundles. Empty fields match all."""

    name: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledReplayBundle) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledReplayBundle]) -> list[ScheduledReplayBundle]:
        matched: list[ScheduledReplayBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_replay_bundles(
    store: ScheduledReplayBundleStore,
    query: ScheduledReplayBundleQuery,
) -> list[ScheduledReplayBundle]:
    return query.apply(store.list())


@dataclass
class ScheduledReplayBundleView:
    """How screens and exports show a scheduled replay bundle."""

    code_text: str
    name: str
    accuracy: str
    weight_text: str
    maximum_text: str
    status_label: str


def to_scheduled_replay_bundle_view(item: ScheduledReplayBundle) -> ScheduledReplayBundleView:
    return ScheduledReplayBundleView(
        code_text=item.code,
        name=item.name,
        accuracy=format(item.accuracy, ".2f"),
        weight_text=format(item.weight, ".2f"),
        maximum_text=format(item.maximum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_replay_bundle_views(items: list[ScheduledReplayBundle]) -> list[ScheduledReplayBundleView]:
    views: list[ScheduledReplayBundleView] = []
    for item in items:
        views.append(to_scheduled_replay_bundle_view(item))
    return views


def sum_scheduled_replay_bundle_view(view: ScheduledReplayBundleView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_weight = float(view.weight_text)
    parsed_maximum = float(view.maximum_text)
    return parsed_accuracy + parsed_weight + parsed_maximum


@dataclass
class ScheduledReplayBundleDesk:
    """Moves scheduled replay bundles through their life cycle and keeps a journal of what it did."""

    store: ScheduledReplayBundleStore
    validator: ScheduledReplayBundleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled replay bundle {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledReplayBundleStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled replay bundle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledReplayBundleStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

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


def new_scheduled_replay_bundle_desk(store: ScheduledReplayBundleStore, clock: Clock) -> ScheduledReplayBundleDesk:
    return ScheduledReplayBundleDesk(
        store=store,
        validator=default_scheduled_replay_bundle_validator(),
        clock=clock,
        journal=[],
    )


def scheduled_replay_bundle_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def merge_scheduled_replay_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_scheduled_replay_bundle_code(code: str) -> str:
    """Puts a scheduled replay bundle code in its canonical SRB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SRB-"):
        return clean
    return f"SRB-{clean.replace(' ', '-')}"


def scheduled_replay_bundle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 57953.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 57953.0:
            break
        spent += amount
        accepted += 1
    return accepted
