"""Tiered purpose targets: the record, its validation rules, stores, views, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.access_request.rollup.scheduled_access_request_manifest import (
    ScheduledAccessRequestManifest,
)
from acme_data.domains.governance.access_request.rollup.weighted_access_request_rollup import (
    normalize_weighted_access_request_rollup_code,
)
from acme_data.domains.governance.masking_rule.draft.masking_rule_draft import MaskingRuleDraft
from acme_data.domains.governance.masking_rule.draft.scheduled_masking_rule_threshold import (
    classify_scheduled_masking_rule_threshold,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class TieredPurposeTargetStatus(StrEnum):
    """Where a tiered purpose target is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class TieredPurposeTarget:
    """The record of a tiered purpose target and its current status."""

    code: str
    name: str
    column: str
    channel: str
    owner_id: str
    contact_email: str
    ends_at: int
    owner_team: str
    updated_at: int
    title: str
    status: TieredPurposeTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredPurposeTargetStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: TieredPurposeTargetStatus) -> bool:
        match self.status:
            case TieredPurposeTargetStatus.IDLE:
                return next_ == TieredPurposeTargetStatus.WARMING or next_ == TieredPurposeTargetStatus.READY
            case TieredPurposeTargetStatus.WARMING:
                match next_:
                    case TieredPurposeTargetStatus.READY | TieredPurposeTargetStatus.DRAINING:
                        return True
                return False
            case TieredPurposeTargetStatus.READY:
                match next_:
                    case TieredPurposeTargetStatus.DRAINING | TieredPurposeTargetStatus.STOPPED:
                        return True
                return False
            case TieredPurposeTargetStatus.DRAINING:
                return next_ == TieredPurposeTargetStatus.STOPPED
        return False

    def move_to(self, next_: TieredPurposeTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered purpose target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def adjusted_total(self) -> float:
        return round(float(self.updated_at) - float(self.ends_at), 2)

    def copy(self) -> TieredPurposeTarget:
        return TieredPurposeTarget(
            code=self.code,
            name=self.name,
            column=self.column,
            channel=self.channel,
            owner_id=self.owner_id,
            contact_email=self.contact_email,
            ends_at=self.ends_at,
            owner_team=self.owner_team,
            updated_at=self.updated_at,
            title=self.title,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_tiered_purpose_target(code: str, name: str) -> TieredPurposeTarget:
    """Starts a tiered purpose target in status idle."""
    return TieredPurposeTarget(
        code=code,
        name=name,
        column="",
        channel="",
        owner_id="",
        contact_email="",
        ends_at=0,
        owner_team="",
        updated_at=0,
        title="",
        status=TieredPurposeTargetStatus.IDLE,
    )


class TieredPurposeTargetRule(Protocol):
    """A rule a tiered purpose target must pass. Check returns its problems, or none."""

    def check(self, item: TieredPurposeTarget) -> list[str]: ...


@dataclass
class TieredPurposeTargetCodeLengthRule:
    max_length: int

    def check(self, item: TieredPurposeTarget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredPurposeTargetEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: TieredPurposeTarget) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredPurposeTargetColumnLengthRule:
    max_length: int

    def check(self, item: TieredPurposeTarget) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredPurposeTargetNameLengthRule:
    max_length: int

    def check(self, item: TieredPurposeTarget) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredPurposeTargetValidator:
    """Runs every rule of a tiered purpose target."""

    rules: list[TieredPurposeTargetRule]

    def validate(self, item: TieredPurposeTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredPurposeTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredPurposeTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_purpose_target_validator() -> TieredPurposeTargetValidator:
    return TieredPurposeTargetValidator(
        rules=[TieredPurposeTargetCodeLengthRule(max_length=64), TieredPurposeTargetEndsAtRangeRule(min=1000, max=86400), TieredPurposeTargetColumnLengthRule(max_length=3600), TieredPurposeTargetNameLengthRule(max_length=64)],
    )


class TieredPurposeTargetStore(Protocol):
    """Keeps tiered purpose targets by code."""

    def find(self, code: str) -> TieredPurposeTarget | None: ...

    def save(self, item: TieredPurposeTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredPurposeTarget]: ...


@dataclass
class MemoryTieredPurposeTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredPurposeTarget]
    order: list[str]

    def find(self, code: str) -> TieredPurposeTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredPurposeTarget) -> None:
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

    def list(self) -> list[TieredPurposeTarget]:
        out: list[TieredPurposeTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_purpose_target_store() -> TieredPurposeTargetStore:
    return MemoryTieredPurposeTargetStore(items={}, order=[])


@dataclass
class CachedTieredPurposeTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredPurposeTargetStore
    entries: dict[str, TieredPurposeTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredPurposeTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredPurposeTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredPurposeTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredPurposeTarget]:
        return self.inner.list()


def new_cached_tiered_purpose_target_store(
    inner: MemoryTieredPurposeTargetStore,
    ttl: int,
    clock: Clock,
) -> TieredPurposeTargetStore:
    return CachedTieredPurposeTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredPurposeTargetQuery:
    """Selects tiered purpose targets. Empty fields match all."""

    channel: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredPurposeTarget) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredPurposeTarget]) -> list[TieredPurposeTarget]:
        matched: list[TieredPurposeTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_purpose_targets(
    store: TieredPurposeTargetStore,
    query: TieredPurposeTargetQuery,
) -> list[TieredPurposeTarget]:
    return query.apply(store.list())


@dataclass
class TieredPurposeTargetView:
    """How screens and exports show a tiered purpose target."""

    code: str
    name: str
    column: str
    channel: str
    owner_id: str
    contact_email: str
    ends_at: str
    owner_team: str
    updated_at: str
    title: str
    status_label: str


def to_tiered_purpose_target_view(item: TieredPurposeTarget) -> TieredPurposeTargetView:
    return TieredPurposeTargetView(
        code=item.code,
        name=truncate(item.name, 64),
        column=item.column,
        channel=item.channel,
        owner_id=item.owner_id,
        contact_email=item.contact_email,
        ends_at=str(item.ends_at),
        owner_team=truncate(item.owner_team, 40),
        updated_at=str(item.updated_at),
        title=item.title,
        status_label=f"{item.status}".upper(),
    )


def to_tiered_purpose_target_views(items: list[TieredPurposeTarget]) -> list[TieredPurposeTargetView]:
    views: list[TieredPurposeTargetView] = []
    for item in items:
        views.append(to_tiered_purpose_target_view(item))
    return views


def sum_tiered_purpose_target_view(view: TieredPurposeTargetView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_updated_at = int(view.updated_at)
    return float(parsed_ends_at) + float(parsed_updated_at)


@dataclass
class TieredPurposeTargetCoordinator:
    """Moves tiered purpose targets through their life cycle and keeps a journal of what it did."""

    store: TieredPurposeTargetStore
    validator: TieredPurposeTargetValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered purpose target {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredPurposeTargetStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered purpose target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredPurposeTargetStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_tiered_purpose_target_coordinator(
    store: TieredPurposeTargetStore,
    clock: Clock,
) -> TieredPurposeTargetCoordinator:
    return TieredPurposeTargetCoordinator(
        store=store,
        validator=default_tiered_purpose_target_validator(),
        clock=clock,
        journal=[],
    )


def merge_tiered_purpose_target_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_tiered_purpose_target() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-purpose-target")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_masking_rule_drafts_for_target(items: list[MaskingRuleDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_tiered_purpose_targets_from_draft(items: list[MaskingRuleDraft]) -> list[TieredPurposeTarget]:
    out: list[TieredPurposeTarget] = []
    for item in items:
        derived = new_tiered_purpose_target(item.code + "-copy", item.label())
        out.append(derived)
    return out


def score_tiered_purpose_target(item: TieredPurposeTarget) -> str:
    return classify_scheduled_masking_rule_threshold(item.adjusted_total())


def summarize_scheduled_access_request_manifests_for_target(
    items: list[ScheduledAccessRequestManifest],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_tiered_purpose_targets_from_manifest(
    items: list[ScheduledAccessRequestManifest],
) -> list[TieredPurposeTarget]:
    out: list[TieredPurposeTarget] = []
    for item in items:
        derived = new_tiered_purpose_target(item.code + "-draft", item.label())
        out.append(derived)
    return out


def reconcile_tiered_purpose_target(item: TieredPurposeTarget) -> str:
    return normalize_weighted_access_request_rollup_code(item.code)
