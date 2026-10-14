"""Cursor checkpoints: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class CursorCheckpointStatus(StrEnum):
    """Where a cursor checkpoint is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CursorCheckpoint:
    """A cursor checkpoint as the cursor team keeps it."""

    code: str
    title: str
    job_id: str
    updated_at: int
    sample_rate: float
    budget: float
    limit: int
    owner_team: str
    status: CursorCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CursorCheckpointStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CursorCheckpointStatus) -> bool:
        match self.status:
            case CursorCheckpointStatus.PROPOSED:
                return next_ == CursorCheckpointStatus.WITHDRAWN
            case CursorCheckpointStatus.APPROVED:
                match next_:
                    case CursorCheckpointStatus.REJECTED | CursorCheckpointStatus.WITHDRAWN:
                        return True
                return False
            case CursorCheckpointStatus.REJECTED:
                match next_:
                    case CursorCheckpointStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: CursorCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cursor checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_value(self) -> float:
        return round(self.budget + float(self.updated_at), 2)

    def copy(self) -> CursorCheckpoint:
        return CursorCheckpoint(
            code=self.code,
            title=self.title,
            job_id=self.job_id,
            updated_at=self.updated_at,
            sample_rate=self.sample_rate,
            budget=self.budget,
            limit=self.limit,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_cursor_checkpoint(code: str, title: str) -> CursorCheckpoint:
    """Starts a cursor checkpoint in status proposed."""
    return CursorCheckpoint(
        code=code,
        title=title,
        job_id="",
        updated_at=0,
        sample_rate=0.0,
        budget=0.0,
        limit=0,
        owner_team="",
        status=CursorCheckpointStatus.PROPOSED,
    )


class CursorCheckpointRule(Protocol):
    """A rule a cursor checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: CursorCheckpoint) -> list[str]: ...


@dataclass
class CursorCheckpointRequiredCodeRule:
    message: str

    def check(self, item: CursorCheckpoint) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CursorCheckpointLimitRangeRule:
    min: int
    max: int

    def check(self, item: CursorCheckpoint) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CursorCheckpointSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: CursorCheckpoint) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class CursorCheckpointOwnerTeamLengthRule:
    max_length: int

    def check(self, item: CursorCheckpoint) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CursorCheckpointValidator:
    """Runs every rule of a cursor checkpoint."""

    rules: list[CursorCheckpointRule]

    def validate(self, item: CursorCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CursorCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CursorCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cursor_checkpoint_validator() -> CursorCheckpointValidator:
    return CursorCheckpointValidator(
        rules=[CursorCheckpointRequiredCodeRule(message="cursor checkpoint needs an entry"), CursorCheckpointLimitRangeRule(min=16, max=3600), CursorCheckpointSampleRateRangeRule(min=4.1, max=3501.9), CursorCheckpointOwnerTeamLengthRule(max_length=120)],
    )


class CursorCheckpointStore(Protocol):
    """Keeps cursor checkpoints by code."""

    def find(self, code: str) -> CursorCheckpoint | None: ...

    def save(self, item: CursorCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CursorCheckpoint]: ...


@dataclass
class MemoryCursorCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CursorCheckpoint]
    order: list[str]

    def find(self, code: str) -> CursorCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CursorCheckpoint) -> None:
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

    def list(self) -> list[CursorCheckpoint]:
        out: list[CursorCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cursor_checkpoint_store() -> CursorCheckpointStore:
    return MemoryCursorCheckpointStore(items={}, order=[])


@dataclass
class CachedCursorCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCursorCheckpointStore
    entries: dict[str, CursorCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CursorCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CursorCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CursorCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CursorCheckpoint]:
        return self.inner.list()


def new_cached_cursor_checkpoint_store(
    inner: MemoryCursorCheckpointStore,
    ttl: int,
    clock: Clock,
) -> CursorCheckpointStore:
    return CachedCursorCheckpointStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CursorCheckpointQuery:
    """Selects cursor checkpoints. Empty fields match all."""

    owner_team: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: CursorCheckpoint) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CursorCheckpoint]) -> list[CursorCheckpoint]:
        matched: list[CursorCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cursor_checkpoints(store: CursorCheckpointStore, query: CursorCheckpointQuery) -> list[CursorCheckpoint]:
    return query.apply(store.list())


@dataclass
class CursorCheckpointView:
    """How screens and exports show a cursor checkpoint."""

    code: str
    title_text: str
    job_id: str
    updated_at: str
    sample_rate: str
    budget: str
    limit: str
    owner_team_text: str
    status_label: str


def to_cursor_checkpoint_view(item: CursorCheckpoint) -> CursorCheckpointView:
    return CursorCheckpointView(
        code=truncate(item.code, 64),
        title_text=item.title,
        job_id=item.job_id,
        updated_at=str(item.updated_at),
        sample_rate=format(item.sample_rate, ".2f"),
        budget=format(item.budget, ".2f"),
        limit=str(item.limit),
        owner_team_text=truncate(item.owner_team, 40),
        status_label=f"{item.status}".upper(),
    )


def to_cursor_checkpoint_views(items: list[CursorCheckpoint]) -> list[CursorCheckpointView]:
    views: list[CursorCheckpointView] = []
    for item in items:
        views.append(to_cursor_checkpoint_view(item))
    return views


def sum_cursor_checkpoint_view(view: CursorCheckpointView) -> float:
    parsed_updated_at = int(view.updated_at)
    parsed_sample_rate = float(view.sample_rate)
    parsed_budget = float(view.budget)
    return float(parsed_updated_at) + parsed_sample_rate + parsed_budget


@dataclass
class CursorCheckpointService:
    """Moves cursor checkpoints through their life cycle and keeps a journal of what it did."""

    store: CursorCheckpointStore
    validator: CursorCheckpointValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cursor checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(CursorCheckpointStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cursor checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CursorCheckpointStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_cursor_checkpoint_service(store: CursorCheckpointStore, clock: Clock) -> CursorCheckpointService:
    return CursorCheckpointService(
        store=store,
        validator=default_cursor_checkpoint_validator(),
        clock=clock,
        journal=[],
    )


def cursor_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.14
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_cursor_checkpoint_code(code: str) -> str:
    """Puts a cursor checkpoint code in its canonical CC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CC-"):
        return clean
    return f"CC-{clean.replace(' ', '-')}"
