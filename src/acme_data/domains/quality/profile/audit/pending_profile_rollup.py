"""Pending profile rollups: the record, its validation rules, stores, views, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.check_run.run_policy.capped_check_run_rule import classify_capped_check_run_rule
from acme_data.domains.quality.check_run.run_policy.legacy_check_run_policy import LegacyCheckRunPolicy
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class PendingProfileRollupStatus(StrEnum):
    """Where a pending profile rollup is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PendingProfileRollup:
    """One pending profile rollup, with what the planners need to act on it."""

    code: str
    label: str
    active: bool
    score: float
    starts_at: int
    status: PendingProfileRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingProfileRollupStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PendingProfileRollupStatus) -> bool:
        match self.status:
            case PendingProfileRollupStatus.REQUESTED:
                match next_:
                    case PendingProfileRollupStatus.REVOKED:
                        return True
                return False
            case PendingProfileRollupStatus.GRANTED:
                match next_:
                    case PendingProfileRollupStatus.REVOKED | PendingProfileRollupStatus.EXPIRED:
                        return True
                return False
            case PendingProfileRollupStatus.REVOKED:
                return next_ == PendingProfileRollupStatus.EXPIRED
        return False

    def move_to(self, next_: PendingProfileRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending profile rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def net_value(self) -> float:
        return round(self.score * float(self.starts_at), 2)

    def copy(self) -> PendingProfileRollup:
        return PendingProfileRollup(
            code=self.code,
            label=self.label,
            active=self.active,
            score=self.score,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_pending_profile_rollup(code: str, label: str) -> PendingProfileRollup:
    """Starts a pending profile rollup in status requested."""
    return PendingProfileRollup(
        code=code,
        label=label,
        active=False,
        score=0.0,
        starts_at=0,
        status=PendingProfileRollupStatus.REQUESTED,
    )


class PendingProfileRollupRule(Protocol):
    """A rule a pending profile rollup must pass. Check returns its problems, or none."""

    def check(self, item: PendingProfileRollup) -> list[str]: ...


@dataclass
class PendingProfileRollupCodeLengthRule:
    max_length: int

    def check(self, item: PendingProfileRollup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingProfileRollupCodePrefixRule:
    prefix: str

    def check(self, item: PendingProfileRollup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingProfileRollupStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: PendingProfileRollup) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingProfileRollupValidator:
    """Runs every rule of a pending profile rollup."""

    rules: list[PendingProfileRollupRule]

    def validate(self, item: PendingProfileRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingProfileRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingProfileRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_profile_rollup_validator() -> PendingProfileRollupValidator:
    return PendingProfileRollupValidator(
        rules=[PendingProfileRollupCodeLengthRule(max_length=1000), PendingProfileRollupCodePrefixRule(prefix="Q"), PendingProfileRollupStartsAtRangeRule(min=64, max=86400)],
    )


class PendingProfileRollupStore(Protocol):
    """Keeps pending profile rollups by code."""

    def find(self, code: str) -> PendingProfileRollup | None: ...

    def save(self, item: PendingProfileRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingProfileRollup]: ...


@dataclass
class MemoryPendingProfileRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingProfileRollup]
    order: list[str]

    def find(self, code: str) -> PendingProfileRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingProfileRollup) -> None:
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

    def list(self) -> list[PendingProfileRollup]:
        out: list[PendingProfileRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_profile_rollup_store() -> PendingProfileRollupStore:
    return MemoryPendingProfileRollupStore(items={}, order=[])


@dataclass
class CachedPendingProfileRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingProfileRollupStore
    entries: dict[str, PendingProfileRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingProfileRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingProfileRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingProfileRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingProfileRollup]:
        return self.inner.list()


def new_cached_pending_profile_rollup_store(
    inner: MemoryPendingProfileRollupStore,
    ttl: int,
    clock: Clock,
) -> PendingProfileRollupStore:
    return CachedPendingProfileRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingProfileRollupQuery:
    """Selects pending profile rollups. Empty fields match all."""

    label: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingProfileRollup) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingProfileRollup]) -> list[PendingProfileRollup]:
        matched: list[PendingProfileRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_profile_rollups(
    store: PendingProfileRollupStore,
    query: PendingProfileRollupQuery,
) -> list[PendingProfileRollup]:
    return query.apply(store.list())


@dataclass
class PendingProfileRollupView:
    """How screens and exports show a pending profile rollup."""

    code: str
    label: str
    active: str
    score: str
    starts_at_text: str
    status_label: str


def to_pending_profile_rollup_view(item: PendingProfileRollup) -> PendingProfileRollupView:
    return PendingProfileRollupView(
        code=item.code,
        label=item.label,
        active=f"{item.active}",
        score=format(item.score, ".2f"),
        starts_at_text=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_pending_profile_rollup_views(items: list[PendingProfileRollup]) -> list[PendingProfileRollupView]:
    views: list[PendingProfileRollupView] = []
    for item in items:
        views.append(to_pending_profile_rollup_view(item))
    return views


def sum_pending_profile_rollup_view(view: PendingProfileRollupView) -> float:
    parsed_score = float(view.score)
    parsed_starts_at = int(view.starts_at_text)
    return parsed_score + float(parsed_starts_at)


@dataclass
class PendingProfileRollupManager:
    """Moves pending profile rollups through their life cycle and keeps a journal of what it did."""

    store: PendingProfileRollupStore
    validator: PendingProfileRollupValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending profile rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingProfileRollupStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending profile rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingProfileRollupStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_pending_profile_rollup_manager(
    store: PendingProfileRollupStore,
    clock: Clock,
) -> PendingProfileRollupManager:
    return PendingProfileRollupManager(
        store=store,
        validator=default_pending_profile_rollup_validator(),
        clock=clock,
        journal=[],
    )


def pending_profile_rollup_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def pending_profile_rollup_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.89
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_pending_profile_rollup_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_pending_profile_rollup(score: float) -> str:
    """Names the band a pending profile rollup score falls in."""
    if score < 25.2:
        return "minimal"
    if score < 52.3:
        return "watch"
    return "critical"


def summarize_legacy_check_run_policies_for_rollup(items: list[LegacyCheckRunPolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_pending_profile_rollups_from_policy(items: list[LegacyCheckRunPolicy]) -> list[PendingProfileRollup]:
    out: list[PendingProfileRollup] = []
    for item in items:
        derived = new_pending_profile_rollup(item.code + "-next", item.label())
        out.append(derived)
    return out


def match_pending_profile_rollup(item: PendingProfileRollup) -> str:
    return classify_capped_check_run_rule(item.net_value())
