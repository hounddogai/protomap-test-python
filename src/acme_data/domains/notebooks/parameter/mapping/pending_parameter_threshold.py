"""Pending parameter thresholds: the record, its validation rules, stores, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.schedule.schedule_override.strict_schedule_digest import (
    StrictScheduleDigest,
    classify_strict_schedule_digest,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize


class PendingParameterThresholdStatus(StrEnum):
    """Where a pending parameter threshold is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PendingParameterThreshold:
    """A pending parameter threshold. Its code is unique within a tenant."""

    code: str
    label: str
    limit: int
    owner_team: str
    amount: float
    tags: list[str]
    feature_name: str
    status: PendingParameterThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingParameterThresholdStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PendingParameterThresholdStatus) -> bool:
        match self.status:
            case PendingParameterThresholdStatus.NEW:
                return next_ == PendingParameterThresholdStatus.RUNNING or next_ == PendingParameterThresholdStatus.FAILED
            case PendingParameterThresholdStatus.QUEUED:
                match next_:
                    case PendingParameterThresholdStatus.DONE | PendingParameterThresholdStatus.FAILED:
                        return True
                return False
            case PendingParameterThresholdStatus.RUNNING:
                return next_ == PendingParameterThresholdStatus.FAILED
            case PendingParameterThresholdStatus.DONE:
                return next_ == PendingParameterThresholdStatus.FAILED
        return False

    def move_to(self, next_: PendingParameterThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending parameter threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_volume(self) -> float:
        return round(self.amount - float(self.limit), 2)

    def copy(self) -> PendingParameterThreshold:
        return PendingParameterThreshold(
            code=self.code,
            label=self.label,
            limit=self.limit,
            owner_team=self.owner_team,
            amount=self.amount,
            tags=self.tags,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_pending_parameter_threshold(code: str, label: str) -> PendingParameterThreshold:
    """Starts a pending parameter threshold in status new."""
    return PendingParameterThreshold(
        code=code,
        label=label,
        limit=0,
        owner_team="",
        amount=0.0,
        tags=[],
        feature_name="",
        status=PendingParameterThresholdStatus.NEW,
    )


class PendingParameterThresholdRule(Protocol):
    """A rule a pending parameter threshold must pass. Check returns its problems, or none."""

    def check(self, item: PendingParameterThreshold) -> list[str]: ...


@dataclass
class PendingParameterThresholdOwnerTeamLengthRule:
    max_length: int

    def check(self, item: PendingParameterThreshold) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingParameterThresholdRequiredLabelRule:
    message: str

    def check(self, item: PendingParameterThreshold) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingParameterThresholdRequiredOwnerTeamRule:
    message: str

    def check(self, item: PendingParameterThreshold) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingParameterThresholdValidator:
    """Runs every rule of a pending parameter threshold."""

    rules: list[PendingParameterThresholdRule]

    def validate(self, item: PendingParameterThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingParameterThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingParameterThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_parameter_threshold_validator() -> PendingParameterThresholdValidator:
    return PendingParameterThresholdValidator(
        rules=[PendingParameterThresholdOwnerTeamLengthRule(max_length=64), PendingParameterThresholdRequiredLabelRule(message="pending parameter threshold needs this field"), PendingParameterThresholdRequiredOwnerTeamRule(message="pending parameter threshold needs an entry")],
    )


class PendingParameterThresholdStore(Protocol):
    """Keeps pending parameter thresholds by code."""

    def find(self, code: str) -> PendingParameterThreshold | None: ...

    def save(self, item: PendingParameterThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingParameterThreshold]: ...


@dataclass
class MemoryPendingParameterThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingParameterThreshold]
    order: list[str]

    def find(self, code: str) -> PendingParameterThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingParameterThreshold) -> None:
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

    def list(self) -> list[PendingParameterThreshold]:
        out: list[PendingParameterThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_parameter_threshold_store() -> PendingParameterThresholdStore:
    return MemoryPendingParameterThresholdStore(items={}, order=[])


@dataclass
class CachedPendingParameterThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingParameterThresholdStore
    entries: dict[str, PendingParameterThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingParameterThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingParameterThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingParameterThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingParameterThreshold]:
        return self.inner.list()


def new_cached_pending_parameter_threshold_store(
    inner: MemoryPendingParameterThresholdStore,
    ttl: int,
    clock: Clock,
) -> PendingParameterThresholdStore:
    return CachedPendingParameterThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingParameterThresholdQuery:
    """Selects pending parameter thresholds. Empty fields match all."""

    owner_team: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingParameterThreshold) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingParameterThreshold]) -> list[PendingParameterThreshold]:
        matched: list[PendingParameterThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_parameter_thresholds(
    store: PendingParameterThresholdStore,
    query: PendingParameterThresholdQuery,
) -> list[PendingParameterThreshold]:
    return query.apply(store.list())


@dataclass
class PendingParameterThresholdManager:
    """Moves pending parameter thresholds through their life cycle and keeps a journal of what it did."""

    store: PendingParameterThresholdStore
    validator: PendingParameterThresholdValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending parameter threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingParameterThresholdStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending parameter threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingParameterThresholdStatus.FAILED)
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


def new_pending_parameter_threshold_manager(
    store: PendingParameterThresholdStore,
    clock: Clock,
) -> PendingParameterThresholdManager:
    return PendingParameterThresholdManager(
        store=store,
        validator=default_pending_parameter_threshold_validator(),
        clock=clock,
        journal=[],
    )


def pending_parameter_threshold_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def merge_pending_parameter_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_strict_schedule_digests_for_threshold(items: list[StrictScheduleDigest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_pending_parameter_thresholds_from_digest(
    items: list[StrictScheduleDigest],
) -> list[PendingParameterThreshold]:
    out: list[PendingParameterThreshold] = []
    for item in items:
        derived = new_pending_parameter_threshold(item.code + "-plan", item.label())
        out.append(derived)
    return out


def apply_pending_parameter_threshold(item: PendingParameterThreshold) -> str:
    return classify_strict_schedule_digest(item.effective_volume())
