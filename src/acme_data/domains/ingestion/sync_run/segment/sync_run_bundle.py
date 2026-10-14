"""Sync run bundles: the record, its validation rules, stores, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.sync_run.rule.sync_run_proposal import SyncRunProposal, classify_sync_run_proposal
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class SyncRunBundleStatus(StrEnum):
    """Where a sync run bundle is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class SyncRunBundle:
    """A sync run bundle as the sync run team keeps it."""

    code: str
    title: str
    pinned: bool
    ends_at: int
    window_days: int
    description: str
    feature_name: str
    status: SyncRunBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SyncRunBundleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: SyncRunBundleStatus) -> bool:
        match self.status:
            case SyncRunBundleStatus.REQUESTED:
                return next_ == SyncRunBundleStatus.EXPIRED
            case SyncRunBundleStatus.GRANTED:
                match next_:
                    case SyncRunBundleStatus.REVOKED:
                        return True
                return False
            case SyncRunBundleStatus.REVOKED:
                return next_ == SyncRunBundleStatus.EXPIRED
        return False

    def move_to(self, next_: SyncRunBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"sync run bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'sync run bundle'} {self.code}"

    def effective_value(self) -> float:
        return round(float(self.ends_at) + float(self.window_days), 2)

    def copy(self) -> SyncRunBundle:
        return SyncRunBundle(
            code=self.code,
            title=self.title,
            pinned=self.pinned,
            ends_at=self.ends_at,
            window_days=self.window_days,
            description=self.description,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_sync_run_bundle(code: str, title: str) -> SyncRunBundle:
    """Starts a sync run bundle in status requested."""
    return SyncRunBundle(
        code=code,
        title=title,
        pinned=False,
        ends_at=0,
        window_days=0,
        description="",
        feature_name="",
        status=SyncRunBundleStatus.REQUESTED,
    )


class SyncRunBundleRule(Protocol):
    """A rule a sync run bundle must pass. Check returns its problems, or none."""

    def check(self, item: SyncRunBundle) -> list[str]: ...


@dataclass
class SyncRunBundleDescriptionLengthRule:
    max_length: int

    def check(self, item: SyncRunBundle) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SyncRunBundleCodeLengthRule:
    max_length: int

    def check(self, item: SyncRunBundle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SyncRunBundleTitleLengthRule:
    max_length: int

    def check(self, item: SyncRunBundle) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SyncRunBundleValidator:
    """Runs every rule of a sync run bundle."""

    rules: list[SyncRunBundleRule]

    def validate(self, item: SyncRunBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SyncRunBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SyncRunBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_sync_run_bundle_validator() -> SyncRunBundleValidator:
    return SyncRunBundleValidator(
        rules=[SyncRunBundleDescriptionLengthRule(max_length=255), SyncRunBundleCodeLengthRule(max_length=120), SyncRunBundleTitleLengthRule(max_length=3600)],
    )


class SyncRunBundleStore(Protocol):
    """Keeps sync run bundles by code."""

    def find(self, code: str) -> SyncRunBundle | None: ...

    def save(self, item: SyncRunBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SyncRunBundle]: ...


@dataclass
class MemorySyncRunBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SyncRunBundle]
    order: list[str]

    def find(self, code: str) -> SyncRunBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SyncRunBundle) -> None:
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

    def list(self) -> list[SyncRunBundle]:
        out: list[SyncRunBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_sync_run_bundle_store() -> SyncRunBundleStore:
    return MemorySyncRunBundleStore(items={}, order=[])


@dataclass
class CachedSyncRunBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySyncRunBundleStore
    entries: dict[str, SyncRunBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SyncRunBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SyncRunBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SyncRunBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SyncRunBundle]:
        return self.inner.list()


def new_cached_sync_run_bundle_store(inner: MemorySyncRunBundleStore, ttl: int, clock: Clock) -> SyncRunBundleStore:
    return CachedSyncRunBundleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SyncRunBundleQuery:
    """Selects sync run bundles. Empty fields match all."""

    title: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: SyncRunBundle) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SyncRunBundle]) -> list[SyncRunBundle]:
        matched: list[SyncRunBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_sync_run_bundles(store: SyncRunBundleStore, query: SyncRunBundleQuery) -> list[SyncRunBundle]:
    return query.apply(store.list())


def sync_run_bundle_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def sync_run_bundle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.59
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_sync_run_proposals_for_bundle(items: list[SyncRunProposal]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_sync_run_bundles_from_proposal(items: list[SyncRunProposal]) -> list[SyncRunBundle]:
    out: list[SyncRunBundle] = []
    for item in items:
        derived = new_sync_run_bundle(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def balance_sync_run_bundle(item: SyncRunBundle) -> str:
    return classify_sync_run_proposal(item.effective_value())
