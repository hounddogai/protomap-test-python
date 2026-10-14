"""Global topic variances: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize


class GlobalTopicVarianceStatus(StrEnum):
    """Where a global topic variance is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class GlobalTopicVariance:
    """A global topic variance. Its code is unique within a tenant."""

    code: str
    title: str
    approved: bool
    owner_team: str
    tags: list[str]
    null_ratio: float
    pinned: bool
    active: bool
    sample_rate: float
    weight: float
    status: GlobalTopicVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalTopicVarianceStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: GlobalTopicVarianceStatus) -> bool:
        match self.status:
            case GlobalTopicVarianceStatus.IDLE:
                match next_:
                    case GlobalTopicVarianceStatus.STOPPED:
                        return True
                return False
            case GlobalTopicVarianceStatus.WARMING:
                match next_:
                    case GlobalTopicVarianceStatus.READY | GlobalTopicVarianceStatus.STOPPED:
                        return True
                return False
            case GlobalTopicVarianceStatus.READY:
                return next_ == GlobalTopicVarianceStatus.DRAINING or next_ == GlobalTopicVarianceStatus.STOPPED
            case GlobalTopicVarianceStatus.DRAINING:
                return next_ == GlobalTopicVarianceStatus.STOPPED
        return False

    def move_to(self, next_: GlobalTopicVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global topic variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'global topic variance'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_load(self) -> float:
        return round(self.null_ratio - self.sample_rate, 2)

    def copy(self) -> GlobalTopicVariance:
        return GlobalTopicVariance(
            code=self.code,
            title=self.title,
            approved=self.approved,
            owner_team=self.owner_team,
            tags=self.tags,
            null_ratio=self.null_ratio,
            pinned=self.pinned,
            active=self.active,
            sample_rate=self.sample_rate,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_global_topic_variance(code: str, title: str) -> GlobalTopicVariance:
    """Starts a global topic variance in status idle."""
    return GlobalTopicVariance(
        code=code,
        title=title,
        approved=False,
        owner_team="",
        tags=[],
        null_ratio=0.0,
        pinned=False,
        active=False,
        sample_rate=0.0,
        weight=0.0,
        status=GlobalTopicVarianceStatus.IDLE,
    )


class GlobalTopicVarianceRule(Protocol):
    """A rule a global topic variance must pass. Check returns its problems, or none."""

    def check(self, item: GlobalTopicVariance) -> list[str]: ...


@dataclass
class GlobalTopicVarianceRequiredCodeRule:
    message: str

    def check(self, item: GlobalTopicVariance) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalTopicVarianceRequiredOwnerTeamRule:
    message: str

    def check(self, item: GlobalTopicVariance) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalTopicVarianceCodePrefixRule:
    prefix: str

    def check(self, item: GlobalTopicVariance) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalTopicVarianceCodeLengthRule:
    max_length: int

    def check(self, item: GlobalTopicVariance) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalTopicVarianceValidator:
    """Runs every rule of a global topic variance."""

    rules: list[GlobalTopicVarianceRule]

    def validate(self, item: GlobalTopicVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalTopicVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalTopicVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_topic_variance_validator() -> GlobalTopicVarianceValidator:
    return GlobalTopicVarianceValidator(
        rules=[GlobalTopicVarianceRequiredCodeRule(message="global topic variance needs an entry"), GlobalTopicVarianceRequiredOwnerTeamRule(message="global topic variance needs this field"), GlobalTopicVarianceCodePrefixRule(prefix="X"), GlobalTopicVarianceCodeLengthRule(max_length=255)],
    )


class GlobalTopicVarianceStore(Protocol):
    """Keeps global topic variances by code."""

    def find(self, code: str) -> GlobalTopicVariance | None: ...

    def save(self, item: GlobalTopicVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalTopicVariance]: ...


@dataclass
class MemoryGlobalTopicVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalTopicVariance]
    order: list[str]

    def find(self, code: str) -> GlobalTopicVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalTopicVariance) -> None:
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

    def list(self) -> list[GlobalTopicVariance]:
        out: list[GlobalTopicVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_topic_variance_store() -> GlobalTopicVarianceStore:
    return MemoryGlobalTopicVarianceStore(items={}, order=[])


@dataclass
class CachedGlobalTopicVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalTopicVarianceStore
    entries: dict[str, GlobalTopicVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalTopicVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalTopicVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalTopicVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalTopicVariance]:
        return self.inner.list()


def new_cached_global_topic_variance_store(
    inner: MemoryGlobalTopicVarianceStore,
    ttl: int,
    clock: Clock,
) -> GlobalTopicVarianceStore:
    return CachedGlobalTopicVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalTopicVarianceQuery:
    """Selects global topic variances. Empty fields match all."""

    owner_team: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalTopicVariance) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalTopicVariance]) -> list[GlobalTopicVariance]:
        matched: list[GlobalTopicVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_topic_variances(
    store: GlobalTopicVarianceStore,
    query: GlobalTopicVarianceQuery,
) -> list[GlobalTopicVariance]:
    return query.apply(store.list())


@dataclass
class GlobalTopicVarianceManager:
    """Moves global topic variances through their life cycle and keeps a journal of what it did."""

    store: GlobalTopicVarianceStore
    validator: GlobalTopicVarianceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global topic variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalTopicVarianceStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global topic variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalTopicVarianceStatus.STOPPED)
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


def new_global_topic_variance_manager(store: GlobalTopicVarianceStore, clock: Clock) -> GlobalTopicVarianceManager:
    return GlobalTopicVarianceManager(
        store=store,
        validator=default_global_topic_variance_validator(),
        clock=clock,
        journal=[],
    )


def global_topic_variance_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 78218.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 78218.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_global_topic_variance_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
