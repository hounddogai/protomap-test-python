"""Global replay digests: the record, its validation rules, stores, views, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.schema.milestone.tiered_schema_agreement import (
    TieredSchemaAgreement,
    classify_tiered_schema_agreement,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class GlobalReplayDigestStatus(StrEnum):
    """Where a global replay digest is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class GlobalReplayDigest:
    """A global replay digest as the replay team keeps it."""

    code: str
    title: str
    retries: int
    revision: int
    watermark: int
    floor_value: float
    updated_at: int
    null_ratio: float
    category: str
    priority: int
    column: str
    status: GlobalReplayDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalReplayDigestStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: GlobalReplayDigestStatus) -> bool:
        match self.status:
            case GlobalReplayDigestStatus.OPEN:
                return next_ == GlobalReplayDigestStatus.REOPENED
            case GlobalReplayDigestStatus.IN_REVIEW:
                return next_ == GlobalReplayDigestStatus.RESOLVED
            case GlobalReplayDigestStatus.RESOLVED:
                return next_ == GlobalReplayDigestStatus.ARCHIVED
            case GlobalReplayDigestStatus.REOPENED:
                match next_:
                    case GlobalReplayDigestStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalReplayDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global replay digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def projected_total(self) -> float:
        return round(float(self.revision) * float(self.watermark), 2)

    def copy(self) -> GlobalReplayDigest:
        return GlobalReplayDigest(
            code=self.code,
            title=self.title,
            retries=self.retries,
            revision=self.revision,
            watermark=self.watermark,
            floor_value=self.floor_value,
            updated_at=self.updated_at,
            null_ratio=self.null_ratio,
            category=self.category,
            priority=self.priority,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_global_replay_digest(code: str, title: str) -> GlobalReplayDigest:
    """Starts a global replay digest in status open."""
    return GlobalReplayDigest(
        code=code,
        title=title,
        retries=0,
        revision=0,
        watermark=0,
        floor_value=0.0,
        updated_at=0,
        null_ratio=0.0,
        category="",
        priority=0,
        column="",
        status=GlobalReplayDigestStatus.OPEN,
    )


class GlobalReplayDigestRule(Protocol):
    """A rule a global replay digest must pass. Check returns its problems, or none."""

    def check(self, item: GlobalReplayDigest) -> list[str]: ...


@dataclass
class GlobalReplayDigestRequiredCodeRule:
    message: str

    def check(self, item: GlobalReplayDigest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalReplayDigestFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: GlobalReplayDigest) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalReplayDigestRevisionRangeRule:
    min: int
    max: int

    def check(self, item: GlobalReplayDigest) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalReplayDigestValidator:
    """Runs every rule of a global replay digest."""

    rules: list[GlobalReplayDigestRule]

    def validate(self, item: GlobalReplayDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalReplayDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalReplayDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_replay_digest_validator() -> GlobalReplayDigestValidator:
    return GlobalReplayDigestValidator(
        rules=[GlobalReplayDigestRequiredCodeRule(message="global replay digest needs an entry"), GlobalReplayDigestFloorValueRangeRule(min=8.2, max=3789.2), GlobalReplayDigestRevisionRangeRule(min=1000, max=86400)],
    )


class GlobalReplayDigestStore(Protocol):
    """Keeps global replay digests by code."""

    def find(self, code: str) -> GlobalReplayDigest | None: ...

    def save(self, item: GlobalReplayDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalReplayDigest]: ...


@dataclass
class MemoryGlobalReplayDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalReplayDigest]
    order: list[str]

    def find(self, code: str) -> GlobalReplayDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalReplayDigest) -> None:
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

    def list(self) -> list[GlobalReplayDigest]:
        out: list[GlobalReplayDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_replay_digest_store() -> GlobalReplayDigestStore:
    return MemoryGlobalReplayDigestStore(items={}, order=[])


@dataclass
class CachedGlobalReplayDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalReplayDigestStore
    entries: dict[str, GlobalReplayDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalReplayDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalReplayDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalReplayDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalReplayDigest]:
        return self.inner.list()


def new_cached_global_replay_digest_store(
    inner: MemoryGlobalReplayDigestStore,
    ttl: int,
    clock: Clock,
) -> GlobalReplayDigestStore:
    return CachedGlobalReplayDigestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalReplayDigestQuery:
    """Selects global replay digests. Empty fields match all."""

    category: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalReplayDigest) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalReplayDigest]) -> list[GlobalReplayDigest]:
        matched: list[GlobalReplayDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_replay_digests(
    store: GlobalReplayDigestStore,
    query: GlobalReplayDigestQuery,
) -> list[GlobalReplayDigest]:
    return query.apply(store.list())


@dataclass
class GlobalReplayDigestView:
    """How screens and exports show a global replay digest."""

    code_text: str
    title: str
    retries: str
    revision_text: str
    watermark: str
    floor_value: str
    updated_at: str
    null_ratio_text: str
    category: str
    priority_text: str
    column: str
    status_label: str


def to_global_replay_digest_view(item: GlobalReplayDigest) -> GlobalReplayDigestView:
    return GlobalReplayDigestView(
        code_text=item.code,
        title=item.title,
        retries=str(item.retries),
        revision_text=str(item.revision),
        watermark=str(item.watermark),
        floor_value=format(item.floor_value, ".2f"),
        updated_at=str(item.updated_at),
        null_ratio_text=format(item.null_ratio, ".2f"),
        category=item.category,
        priority_text=str(item.priority),
        column=item.column,
        status_label=f"{item.status}".upper(),
    )


def to_global_replay_digest_views(items: list[GlobalReplayDigest]) -> list[GlobalReplayDigestView]:
    views: list[GlobalReplayDigestView] = []
    for item in items:
        views.append(to_global_replay_digest_view(item))
    return views


def sum_global_replay_digest_view(view: GlobalReplayDigestView) -> float:
    parsed_retries = int(view.retries)
    parsed_revision = int(view.revision_text)
    parsed_watermark = int(view.watermark)
    return float(parsed_retries) + float(parsed_revision) + float(parsed_watermark)


@dataclass
class GlobalReplayDigestCoordinator:
    """Moves global replay digests through their life cycle and keeps a journal of what it did."""

    store: GlobalReplayDigestStore
    validator: GlobalReplayDigestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global replay digest {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalReplayDigestStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global replay digest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalReplayDigestStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_global_replay_digest_coordinator(
    store: GlobalReplayDigestStore,
    clock: Clock,
) -> GlobalReplayDigestCoordinator:
    return GlobalReplayDigestCoordinator(
        store=store,
        validator=default_global_replay_digest_validator(),
        clock=clock,
        journal=[],
    )


def global_replay_digest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.6
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_global_replay_digest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-replay-digest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def global_replay_digest_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def summarize_tiered_schema_agreements_for_digest(items: list[TieredSchemaAgreement]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_global_replay_digests_from_agreement(items: list[TieredSchemaAgreement]) -> list[GlobalReplayDigest]:
    out: list[GlobalReplayDigest] = []
    for item in items:
        derived = new_global_replay_digest(item.code + "-next", item.label())
        out.append(derived)
    return out


def summarize_global_replay_digest(item: GlobalReplayDigest) -> str:
    return classify_tiered_schema_agreement(item.projected_total())
