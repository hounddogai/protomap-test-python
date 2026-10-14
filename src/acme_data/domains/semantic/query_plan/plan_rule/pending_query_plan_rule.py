"""Pending query plan rules: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class PendingQueryPlanRuleStatus(StrEnum):
    """Where a pending query plan rule is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PendingQueryPlanRule:
    """The record of a pending query plan rule and its current status."""

    code: str
    title: str
    archived: bool
    bytes_scanned: int
    minimum: float
    status: PendingQueryPlanRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingQueryPlanRuleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PendingQueryPlanRuleStatus) -> bool:
        match self.status:
            case PendingQueryPlanRuleStatus.NEW:
                match next_:
                    case PendingQueryPlanRuleStatus.QUEUED:
                        return True
                return False
            case PendingQueryPlanRuleStatus.QUEUED:
                match next_:
                    case PendingQueryPlanRuleStatus.RUNNING | PendingQueryPlanRuleStatus.FAILED:
                        return True
                return False
            case PendingQueryPlanRuleStatus.RUNNING:
                return next_ == PendingQueryPlanRuleStatus.DONE
            case PendingQueryPlanRuleStatus.DONE:
                return next_ == PendingQueryPlanRuleStatus.FAILED
        return False

    def move_to(self, next_: PendingQueryPlanRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending query plan rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_volume(self) -> float:
        return round(float(self.bytes_scanned) - self.minimum, 2)

    def copy(self) -> PendingQueryPlanRule:
        return PendingQueryPlanRule(
            code=self.code,
            title=self.title,
            archived=self.archived,
            bytes_scanned=self.bytes_scanned,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_pending_query_plan_rule(code: str, title: str) -> PendingQueryPlanRule:
    """Starts a pending query plan rule in status new."""
    return PendingQueryPlanRule(
        code=code,
        title=title,
        archived=False,
        bytes_scanned=0,
        minimum=0.0,
        status=PendingQueryPlanRuleStatus.NEW,
    )


class PendingQueryPlanRuleRule(Protocol):
    """A rule a pending query plan rule must pass. Check returns its problems, or none."""

    def check(self, item: PendingQueryPlanRule) -> list[str]: ...


@dataclass
class PendingQueryPlanRuleMinimumRangeRule:
    min: float
    max: float

    def check(self, item: PendingQueryPlanRule) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingQueryPlanRuleBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: PendingQueryPlanRule) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class PendingQueryPlanRuleArchivedGuardRule:
    limit: int

    def check(self, item: PendingQueryPlanRule) -> list[str]:
        if item.archived and item.bytes_scanned > self.limit:
            return [f"bytes scanned {item.bytes_scanned} exceeds {self.limit} while archived"]
        return []


@dataclass
class PendingQueryPlanRuleRequiredTitleRule:
    message: str

    def check(self, item: PendingQueryPlanRule) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingQueryPlanRuleRequiredCodeRule:
    message: str

    def check(self, item: PendingQueryPlanRule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingQueryPlanRuleValidator:
    """Runs every rule of a pending query plan rule."""

    rules: list[PendingQueryPlanRuleRule]

    def validate(self, item: PendingQueryPlanRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingQueryPlanRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingQueryPlanRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_query_plan_rule_validator() -> PendingQueryPlanRuleValidator:
    return PendingQueryPlanRuleValidator(
        rules=[PendingQueryPlanRuleMinimumRangeRule(min=2.5, max=3593.5), PendingQueryPlanRuleBytesScannedRangeRule(min=16, max=120), PendingQueryPlanRuleArchivedGuardRule(limit=80), PendingQueryPlanRuleRequiredTitleRule(message="pending query plan rule needs an entry"), PendingQueryPlanRuleRequiredCodeRule(message="pending query plan rule needs an entry")],
    )


class PendingQueryPlanRuleStore(Protocol):
    """Keeps pending query plan rules by code."""

    def find(self, code: str) -> PendingQueryPlanRule | None: ...

    def save(self, item: PendingQueryPlanRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingQueryPlanRule]: ...


@dataclass
class MemoryPendingQueryPlanRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingQueryPlanRule]
    order: list[str]

    def find(self, code: str) -> PendingQueryPlanRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingQueryPlanRule) -> None:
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

    def list(self) -> list[PendingQueryPlanRule]:
        out: list[PendingQueryPlanRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_query_plan_rule_store() -> PendingQueryPlanRuleStore:
    return MemoryPendingQueryPlanRuleStore(items={}, order=[])


@dataclass
class CachedPendingQueryPlanRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingQueryPlanRuleStore
    entries: dict[str, PendingQueryPlanRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingQueryPlanRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingQueryPlanRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingQueryPlanRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingQueryPlanRule]:
        return self.inner.list()


def new_cached_pending_query_plan_rule_store(
    inner: MemoryPendingQueryPlanRuleStore,
    ttl: int,
    clock: Clock,
) -> PendingQueryPlanRuleStore:
    return CachedPendingQueryPlanRuleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingQueryPlanRuleQuery:
    """Selects pending query plan rules. Empty fields match all."""

    title: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingQueryPlanRule) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingQueryPlanRule]) -> list[PendingQueryPlanRule]:
        matched: list[PendingQueryPlanRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_query_plan_rules(
    store: PendingQueryPlanRuleStore,
    query: PendingQueryPlanRuleQuery,
) -> list[PendingQueryPlanRule]:
    return query.apply(store.list())


@dataclass
class PendingQueryPlanRuleService:
    """Moves pending query plan rules through their life cycle and keeps a journal of what it did."""

    store: PendingQueryPlanRuleStore
    validator: PendingQueryPlanRuleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending query plan rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingQueryPlanRuleStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending query plan rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingQueryPlanRuleStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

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


def new_pending_query_plan_rule_service(
    store: PendingQueryPlanRuleStore,
    clock: Clock,
) -> PendingQueryPlanRuleService:
    return PendingQueryPlanRuleService(
        store=store,
        validator=default_pending_query_plan_rule_validator(),
        clock=clock,
        journal=[],
    )


def probe_pending_query_plan_rule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-query-plan-rule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def pending_query_plan_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 47049.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 47049.0:
            break
        spent += amount
        accepted += 1
    return accepted
