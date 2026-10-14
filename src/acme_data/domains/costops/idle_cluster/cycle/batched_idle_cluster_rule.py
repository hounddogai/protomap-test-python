"""Batched idle cluster rules: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class BatchedIdleClusterRuleStatus(StrEnum):
    """Where a batched idle cluster rule is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class BatchedIdleClusterRule:
    """The record of a batched idle cluster rule and its current status."""

    code: str
    label: str
    created_at: int
    discount: float
    country: str
    visible: bool
    maximum: float
    owner_team: str
    status: BatchedIdleClusterRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedIdleClusterRuleStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: BatchedIdleClusterRuleStatus) -> bool:
        match self.status:
            case BatchedIdleClusterRuleStatus.DRAFT:
                match next_:
                    case BatchedIdleClusterRuleStatus.SUSPENDED:
                        return True
                return False
            case BatchedIdleClusterRuleStatus.PENDING:
                return next_ == BatchedIdleClusterRuleStatus.SUSPENDED or next_ == BatchedIdleClusterRuleStatus.CLOSED
            case BatchedIdleClusterRuleStatus.ACTIVE:
                match next_:
                    case BatchedIdleClusterRuleStatus.SUSPENDED:
                        return True
                return False
            case BatchedIdleClusterRuleStatus.SUSPENDED:
                match next_:
                    case BatchedIdleClusterRuleStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedIdleClusterRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched idle cluster rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_value(self) -> float:
        return round(self.maximum + float(self.created_at), 2)

    def copy(self) -> BatchedIdleClusterRule:
        return BatchedIdleClusterRule(
            code=self.code,
            label=self.label,
            created_at=self.created_at,
            discount=self.discount,
            country=self.country,
            visible=self.visible,
            maximum=self.maximum,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_batched_idle_cluster_rule(code: str, label: str) -> BatchedIdleClusterRule:
    """Starts a batched idle cluster rule in status draft."""
    return BatchedIdleClusterRule(
        code=code,
        label=label,
        created_at=0,
        discount=0.0,
        country="",
        visible=False,
        maximum=0.0,
        owner_team="",
        status=BatchedIdleClusterRuleStatus.DRAFT,
    )


class BatchedIdleClusterRuleRule(Protocol):
    """A rule a batched idle cluster rule must pass. Check returns its problems, or none."""

    def check(self, item: BatchedIdleClusterRule) -> list[str]: ...


@dataclass
class BatchedIdleClusterRuleCodeLengthRule:
    max_length: int

    def check(self, item: BatchedIdleClusterRule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedIdleClusterRuleRequiredOwnerTeamRule:
    message: str

    def check(self, item: BatchedIdleClusterRule) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedIdleClusterRuleCodePrefixRule:
    prefix: str

    def check(self, item: BatchedIdleClusterRule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedIdleClusterRuleOwnerTeamLengthRule:
    max_length: int

    def check(self, item: BatchedIdleClusterRule) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedIdleClusterRuleAllowedCountryRule:
    allowed: list[str]

    def check(self, item: BatchedIdleClusterRule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.country) in self.allowed:
            return [f"country {item.country} is unknown"]
        return []


@dataclass
class BatchedIdleClusterRuleValidator:
    """Runs every rule of a batched idle cluster rule."""

    rules: list[BatchedIdleClusterRuleRule]

    def validate(self, item: BatchedIdleClusterRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedIdleClusterRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedIdleClusterRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_idle_cluster_rule_validator() -> BatchedIdleClusterRuleValidator:
    return BatchedIdleClusterRuleValidator(
        rules=[BatchedIdleClusterRuleCodeLengthRule(max_length=32), BatchedIdleClusterRuleRequiredOwnerTeamRule(message="batched idle cluster rule needs an entry"), BatchedIdleClusterRuleCodePrefixRule(prefix="Q"), BatchedIdleClusterRuleOwnerTeamLengthRule(max_length=1000), BatchedIdleClusterRuleAllowedCountryRule(allowed=["weighted", "regional"])],
    )


class BatchedIdleClusterRuleStore(Protocol):
    """Keeps batched idle cluster rules by code."""

    def find(self, code: str) -> BatchedIdleClusterRule | None: ...

    def save(self, item: BatchedIdleClusterRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedIdleClusterRule]: ...


@dataclass
class MemoryBatchedIdleClusterRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedIdleClusterRule]
    order: list[str]

    def find(self, code: str) -> BatchedIdleClusterRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedIdleClusterRule) -> None:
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

    def list(self) -> list[BatchedIdleClusterRule]:
        out: list[BatchedIdleClusterRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_idle_cluster_rule_store() -> BatchedIdleClusterRuleStore:
    return MemoryBatchedIdleClusterRuleStore(items={}, order=[])


@dataclass
class CachedBatchedIdleClusterRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedIdleClusterRuleStore
    entries: dict[str, BatchedIdleClusterRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedIdleClusterRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedIdleClusterRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedIdleClusterRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedIdleClusterRule]:
        return self.inner.list()


def new_cached_batched_idle_cluster_rule_store(
    inner: MemoryBatchedIdleClusterRuleStore,
    ttl: int,
    clock: Clock,
) -> BatchedIdleClusterRuleStore:
    return CachedBatchedIdleClusterRuleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedIdleClusterRuleQuery:
    """Selects batched idle cluster rules. Empty fields match all."""

    country: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedIdleClusterRule) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedIdleClusterRule]) -> list[BatchedIdleClusterRule]:
        matched: list[BatchedIdleClusterRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_idle_cluster_rules(
    store: BatchedIdleClusterRuleStore,
    query: BatchedIdleClusterRuleQuery,
) -> list[BatchedIdleClusterRule]:
    return query.apply(store.list())


@dataclass
class BatchedIdleClusterRuleManager:
    """Moves batched idle cluster rules through their life cycle and keeps a journal of what it did."""

    store: BatchedIdleClusterRuleStore
    validator: BatchedIdleClusterRuleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched idle cluster rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedIdleClusterRuleStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched idle cluster rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedIdleClusterRuleStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_batched_idle_cluster_rule_manager(
    store: BatchedIdleClusterRuleStore,
    clock: Clock,
) -> BatchedIdleClusterRuleManager:
    return BatchedIdleClusterRuleManager(
        store=store,
        validator=default_batched_idle_cluster_rule_validator(),
        clock=clock,
        journal=[],
    )


def batched_idle_cluster_rule_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def batched_idle_cluster_rule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.8
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
