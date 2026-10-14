"""Tiered dead letter scores: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class TieredDeadLetterScoreStatus(StrEnum):
    """Where a tiered dead letter score is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class TieredDeadLetterScore:
    """One tiered dead letter score, with what the planners need to act on it."""

    code: str
    label: str
    created_at: int
    starts_at: int
    owner_team: str
    attributes: dict[str, str]
    status: TieredDeadLetterScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredDeadLetterScoreStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: TieredDeadLetterScoreStatus) -> bool:
        match self.status:
            case TieredDeadLetterScoreStatus.NEW:
                match next_:
                    case TieredDeadLetterScoreStatus.DONE | TieredDeadLetterScoreStatus.FAILED:
                        return True
                return False
            case TieredDeadLetterScoreStatus.QUEUED:
                match next_:
                    case TieredDeadLetterScoreStatus.RUNNING | TieredDeadLetterScoreStatus.DONE:
                        return True
                return False
            case TieredDeadLetterScoreStatus.RUNNING:
                return next_ == TieredDeadLetterScoreStatus.FAILED
            case TieredDeadLetterScoreStatus.DONE:
                return next_ == TieredDeadLetterScoreStatus.FAILED
        return False

    def move_to(self, next_: TieredDeadLetterScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered dead letter score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_exposure(self) -> float:
        return round(float(self.starts_at) - float(self.created_at), 2)

    def copy(self) -> TieredDeadLetterScore:
        return TieredDeadLetterScore(
            code=self.code,
            label=self.label,
            created_at=self.created_at,
            starts_at=self.starts_at,
            owner_team=self.owner_team,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_tiered_dead_letter_score(code: str, label: str) -> TieredDeadLetterScore:
    """Starts a tiered dead letter score in status new."""
    return TieredDeadLetterScore(
        code=code,
        label=label,
        created_at=0,
        starts_at=0,
        owner_team="",
        attributes={},
        status=TieredDeadLetterScoreStatus.NEW,
    )


class TieredDeadLetterScoreRule(Protocol):
    """A rule a tiered dead letter score must pass. Check returns its problems, or none."""

    def check(self, item: TieredDeadLetterScore) -> list[str]: ...


@dataclass
class TieredDeadLetterScoreRequiredOwnerTeamRule:
    message: str

    def check(self, item: TieredDeadLetterScore) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredDeadLetterScoreAllowedCodeRule:
    allowed: list[str]

    def check(self, item: TieredDeadLetterScore) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is above maximum"]
        return []


@dataclass
class TieredDeadLetterScoreCodePrefixRule:
    prefix: str

    def check(self, item: TieredDeadLetterScore) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredDeadLetterScoreValidator:
    """Runs every rule of a tiered dead letter score."""

    rules: list[TieredDeadLetterScoreRule]

    def validate(self, item: TieredDeadLetterScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredDeadLetterScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredDeadLetterScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_dead_letter_score_validator() -> TieredDeadLetterScoreValidator:
    return TieredDeadLetterScoreValidator(
        rules=[TieredDeadLetterScoreRequiredOwnerTeamRule(message="tiered dead letter score needs this field"), TieredDeadLetterScoreAllowedCodeRule(allowed=[]), TieredDeadLetterScoreCodePrefixRule(prefix="OPS")],
    )


class TieredDeadLetterScoreStore(Protocol):
    """Keeps tiered dead letter scores by code."""

    def find(self, code: str) -> TieredDeadLetterScore | None: ...

    def save(self, item: TieredDeadLetterScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredDeadLetterScore]: ...


@dataclass
class MemoryTieredDeadLetterScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredDeadLetterScore]
    order: list[str]

    def find(self, code: str) -> TieredDeadLetterScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredDeadLetterScore) -> None:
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

    def list(self) -> list[TieredDeadLetterScore]:
        out: list[TieredDeadLetterScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_dead_letter_score_store() -> TieredDeadLetterScoreStore:
    return MemoryTieredDeadLetterScoreStore(items={}, order=[])


@dataclass
class CachedTieredDeadLetterScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredDeadLetterScoreStore
    entries: dict[str, TieredDeadLetterScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredDeadLetterScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredDeadLetterScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredDeadLetterScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredDeadLetterScore]:
        return self.inner.list()


def new_cached_tiered_dead_letter_score_store(
    inner: MemoryTieredDeadLetterScoreStore,
    ttl: int,
    clock: Clock,
) -> TieredDeadLetterScoreStore:
    return CachedTieredDeadLetterScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredDeadLetterScoreQuery:
    """Selects tiered dead letter scores. Empty fields match all."""

    owner_team: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredDeadLetterScore) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredDeadLetterScore]) -> list[TieredDeadLetterScore]:
        matched: list[TieredDeadLetterScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_dead_letter_scores(
    store: TieredDeadLetterScoreStore,
    query: TieredDeadLetterScoreQuery,
) -> list[TieredDeadLetterScore]:
    return query.apply(store.list())


@dataclass
class TieredDeadLetterScoreView:
    """How screens and exports show a tiered dead letter score."""

    code: str
    label: str
    created_at: str
    starts_at: str
    owner_team: str
    status_label: str


def to_tiered_dead_letter_score_view(item: TieredDeadLetterScore) -> TieredDeadLetterScoreView:
    return TieredDeadLetterScoreView(
        code=truncate(item.code, 64),
        label=item.label,
        created_at=str(item.created_at),
        starts_at=str(item.starts_at),
        owner_team=item.owner_team,
        status_label=f"{item.status}".upper(),
    )


def to_tiered_dead_letter_score_views(items: list[TieredDeadLetterScore]) -> list[TieredDeadLetterScoreView]:
    views: list[TieredDeadLetterScoreView] = []
    for item in items:
        views.append(to_tiered_dead_letter_score_view(item))
    return views


def sum_tiered_dead_letter_score_view(view: TieredDeadLetterScoreView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_starts_at = int(view.starts_at)
    return float(parsed_created_at) + float(parsed_starts_at)


@dataclass
class TieredDeadLetterScoreService:
    """Moves tiered dead letter scores through their life cycle and keeps a journal of what it did."""

    store: TieredDeadLetterScoreStore
    validator: TieredDeadLetterScoreValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered dead letter score {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredDeadLetterScoreStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered dead letter score {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredDeadLetterScoreStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_tiered_dead_letter_score_service(
    store: TieredDeadLetterScoreStore,
    clock: Clock,
) -> TieredDeadLetterScoreService:
    return TieredDeadLetterScoreService(
        store=store,
        validator=default_tiered_dead_letter_score_validator(),
        clock=clock,
        journal=[],
    )


def tiered_dead_letter_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 68035.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 68035.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_tiered_dead_letter_score() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-dead-letter-score")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_tiered_dead_letter_score_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
