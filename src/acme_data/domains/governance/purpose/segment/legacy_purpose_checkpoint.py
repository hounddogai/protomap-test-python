"""Legacy purpose checkpoints: the record, its validation rules, stores, views, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.purpose.schedule.purpose_schedule import purpose_schedule_weight
from acme_data.domains.governance.purpose.schedule.purpose_snapshot import PurposeSnapshot
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class LegacyPurposeCheckpointStatus(StrEnum):
    """Where a legacy purpose checkpoint is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LegacyPurposeCheckpoint:
    """A legacy purpose checkpoint as the purpose team keeps it."""

    code: str
    name: str
    model_id: str
    archived: bool
    updated_at: int
    cost: float
    contact_email: str
    status: LegacyPurposeCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyPurposeCheckpointStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LegacyPurposeCheckpointStatus) -> bool:
        match self.status:
            case LegacyPurposeCheckpointStatus.OPEN:
                return next_ == LegacyPurposeCheckpointStatus.ARCHIVED
            case LegacyPurposeCheckpointStatus.IN_REVIEW:
                match next_:
                    case LegacyPurposeCheckpointStatus.RESOLVED | LegacyPurposeCheckpointStatus.ARCHIVED:
                        return True
                return False
            case LegacyPurposeCheckpointStatus.RESOLVED:
                return next_ == LegacyPurposeCheckpointStatus.REOPENED
            case LegacyPurposeCheckpointStatus.REOPENED:
                return next_ == LegacyPurposeCheckpointStatus.ARCHIVED
        return False

    def move_to(self, next_: LegacyPurposeCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy purpose checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def weighted_load(self) -> float:
        return round(self.cost * float(self.updated_at), 2)

    def copy(self) -> LegacyPurposeCheckpoint:
        return LegacyPurposeCheckpoint(
            code=self.code,
            name=self.name,
            model_id=self.model_id,
            archived=self.archived,
            updated_at=self.updated_at,
            cost=self.cost,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_legacy_purpose_checkpoint(code: str, name: str) -> LegacyPurposeCheckpoint:
    """Starts a legacy purpose checkpoint in status open."""
    return LegacyPurposeCheckpoint(
        code=code,
        name=name,
        model_id="",
        archived=False,
        updated_at=0,
        cost=0.0,
        contact_email="",
        status=LegacyPurposeCheckpointStatus.OPEN,
    )


class LegacyPurposeCheckpointRule(Protocol):
    """A rule a legacy purpose checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: LegacyPurposeCheckpoint) -> list[str]: ...


@dataclass
class LegacyPurposeCheckpointCodeLengthRule:
    max_length: int

    def check(self, item: LegacyPurposeCheckpoint) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyPurposeCheckpointCodePrefixRule:
    prefix: str

    def check(self, item: LegacyPurposeCheckpoint) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyPurposeCheckpointArchivedGuardRule:
    limit: int

    def check(self, item: LegacyPurposeCheckpoint) -> list[str]:
        if item.archived and item.updated_at > self.limit:
            return [f"updated at {item.updated_at} exceeds {self.limit} while archived"]
        return []


@dataclass
class LegacyPurposeCheckpointCostRangeRule:
    min: float
    max: float

    def check(self, item: LegacyPurposeCheckpoint) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyPurposeCheckpointContactEmailLengthRule:
    max_length: int

    def check(self, item: LegacyPurposeCheckpoint) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyPurposeCheckpointValidator:
    """Runs every rule of a legacy purpose checkpoint."""

    rules: list[LegacyPurposeCheckpointRule]

    def validate(self, item: LegacyPurposeCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyPurposeCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyPurposeCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_purpose_checkpoint_validator() -> LegacyPurposeCheckpointValidator:
    return LegacyPurposeCheckpointValidator(
        rules=[LegacyPurposeCheckpointCodeLengthRule(max_length=3600), LegacyPurposeCheckpointCodePrefixRule(prefix="ACM"), LegacyPurposeCheckpointArchivedGuardRule(limit=3600), LegacyPurposeCheckpointCostRangeRule(min=3.9, max=2317.6), LegacyPurposeCheckpointContactEmailLengthRule(max_length=16)],
    )


class LegacyPurposeCheckpointStore(Protocol):
    """Keeps legacy purpose checkpoints by code."""

    def find(self, code: str) -> LegacyPurposeCheckpoint | None: ...

    def save(self, item: LegacyPurposeCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyPurposeCheckpoint]: ...


@dataclass
class MemoryLegacyPurposeCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyPurposeCheckpoint]
    order: list[str]

    def find(self, code: str) -> LegacyPurposeCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyPurposeCheckpoint) -> None:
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

    def list(self) -> list[LegacyPurposeCheckpoint]:
        out: list[LegacyPurposeCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_purpose_checkpoint_store() -> LegacyPurposeCheckpointStore:
    return MemoryLegacyPurposeCheckpointStore(items={}, order=[])


@dataclass
class CachedLegacyPurposeCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyPurposeCheckpointStore
    entries: dict[str, LegacyPurposeCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyPurposeCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyPurposeCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyPurposeCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyPurposeCheckpoint]:
        return self.inner.list()


def new_cached_legacy_purpose_checkpoint_store(
    inner: MemoryLegacyPurposeCheckpointStore,
    ttl: int,
    clock: Clock,
) -> LegacyPurposeCheckpointStore:
    return CachedLegacyPurposeCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyPurposeCheckpointQuery:
    """Selects legacy purpose checkpoints. Empty fields match all."""

    name: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyPurposeCheckpoint) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyPurposeCheckpoint]) -> list[LegacyPurposeCheckpoint]:
        matched: list[LegacyPurposeCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_purpose_checkpoints(
    store: LegacyPurposeCheckpointStore,
    query: LegacyPurposeCheckpointQuery,
) -> list[LegacyPurposeCheckpoint]:
    return query.apply(store.list())


@dataclass
class LegacyPurposeCheckpointView:
    """How screens and exports show a legacy purpose checkpoint."""

    code: str
    name: str
    model_id: str
    archived: str
    updated_at: str
    cost: str
    contact_email: str
    status_label: str


def to_legacy_purpose_checkpoint_view(item: LegacyPurposeCheckpoint) -> LegacyPurposeCheckpointView:
    return LegacyPurposeCheckpointView(
        code=truncate(item.code, 120),
        name=item.name,
        model_id=item.model_id,
        archived=f"{item.archived}",
        updated_at=str(item.updated_at),
        cost=format(item.cost, ".2f"),
        contact_email=truncate(item.contact_email, 64),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_purpose_checkpoint_views(items: list[LegacyPurposeCheckpoint]) -> list[LegacyPurposeCheckpointView]:
    views: list[LegacyPurposeCheckpointView] = []
    for item in items:
        views.append(to_legacy_purpose_checkpoint_view(item))
    return views


def sum_legacy_purpose_checkpoint_view(view: LegacyPurposeCheckpointView) -> float:
    parsed_updated_at = int(view.updated_at)
    parsed_cost = float(view.cost)
    return float(parsed_updated_at) + parsed_cost


@dataclass
class LegacyPurposeCheckpointManager:
    """Moves legacy purpose checkpoints through their life cycle and keeps a journal of what it did."""

    store: LegacyPurposeCheckpointStore
    validator: LegacyPurposeCheckpointValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy purpose checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyPurposeCheckpointStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy purpose checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyPurposeCheckpointStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_legacy_purpose_checkpoint_manager(
    store: LegacyPurposeCheckpointStore,
    clock: Clock,
) -> LegacyPurposeCheckpointManager:
    return LegacyPurposeCheckpointManager(
        store=store,
        validator=default_legacy_purpose_checkpoint_validator(),
        clock=clock,
        journal=[],
    )


def normalize_legacy_purpose_checkpoint_code(code: str) -> str:
    """Puts a legacy purpose checkpoint code in its canonical LPC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LPC-"):
        return clean
    return f"LPC-{clean.replace(' ', '-')}"


def probe_legacy_purpose_checkpoint() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-purpose-checkpoint")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def legacy_purpose_checkpoint_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 4923.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 4923.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_purpose_snapshots_for_checkpoint(items: list[PurposeSnapshot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_legacy_purpose_checkpoints_from_snapshot(items: list[PurposeSnapshot]) -> list[LegacyPurposeCheckpoint]:
    out: list[LegacyPurposeCheckpoint] = []
    for item in items:
        derived = new_legacy_purpose_checkpoint(item.code + "-next", item.label())
        out.append(derived)
    return out


def summarize_legacy_purpose_checkpoint(item: LegacyPurposeCheckpoint) -> float:
    return purpose_schedule_weight(4, True)
