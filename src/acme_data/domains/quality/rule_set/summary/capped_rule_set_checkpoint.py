"""Capped rule set checkpoints: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedRuleSetCheckpointStatus(StrEnum):
    """Where a capped rule set checkpoint is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CappedRuleSetCheckpoint:
    """The record of a capped rule set checkpoint and its current status."""

    code: str
    name: str
    accuracy: float
    dataset_id: str
    external_ref: str
    version: int
    starts_at: int
    score: float
    drift: float
    watermark: int
    retries: int
    status: CappedRuleSetCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedRuleSetCheckpointStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CappedRuleSetCheckpointStatus) -> bool:
        match self.status:
            case CappedRuleSetCheckpointStatus.IDLE:
                return next_ == CappedRuleSetCheckpointStatus.DRAINING
            case CappedRuleSetCheckpointStatus.WARMING:
                return next_ == CappedRuleSetCheckpointStatus.STOPPED
            case CappedRuleSetCheckpointStatus.READY:
                match next_:
                    case CappedRuleSetCheckpointStatus.DRAINING:
                        return True
                return False
            case CappedRuleSetCheckpointStatus.DRAINING:
                return next_ == CappedRuleSetCheckpointStatus.STOPPED
        return False

    def move_to(self, next_: CappedRuleSetCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped rule set checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def weighted_value(self) -> float:
        return round(float(self.version) + float(self.starts_at), 2)

    def copy(self) -> CappedRuleSetCheckpoint:
        return CappedRuleSetCheckpoint(
            code=self.code,
            name=self.name,
            accuracy=self.accuracy,
            dataset_id=self.dataset_id,
            external_ref=self.external_ref,
            version=self.version,
            starts_at=self.starts_at,
            score=self.score,
            drift=self.drift,
            watermark=self.watermark,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_capped_rule_set_checkpoint(code: str, name: str) -> CappedRuleSetCheckpoint:
    """Starts a capped rule set checkpoint in status idle."""
    return CappedRuleSetCheckpoint(
        code=code,
        name=name,
        accuracy=0.0,
        dataset_id="",
        external_ref="",
        version=0,
        starts_at=0,
        score=0.0,
        drift=0.0,
        watermark=0,
        retries=0,
        status=CappedRuleSetCheckpointStatus.IDLE,
    )


class CappedRuleSetCheckpointRule(Protocol):
    """A rule a capped rule set checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: CappedRuleSetCheckpoint) -> list[str]: ...


@dataclass
class CappedRuleSetCheckpointVersionRangeRule:
    min: int
    max: int

    def check(self, item: CappedRuleSetCheckpoint) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class CappedRuleSetCheckpointRequiredExternalRefRule:
    message: str

    def check(self, item: CappedRuleSetCheckpoint) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedRuleSetCheckpointRequiredCodeRule:
    message: str

    def check(self, item: CappedRuleSetCheckpoint) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedRuleSetCheckpointValidator:
    """Runs every rule of a capped rule set checkpoint."""

    rules: list[CappedRuleSetCheckpointRule]

    def validate(self, item: CappedRuleSetCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedRuleSetCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedRuleSetCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_rule_set_checkpoint_validator() -> CappedRuleSetCheckpointValidator:
    return CappedRuleSetCheckpointValidator(
        rules=[CappedRuleSetCheckpointVersionRangeRule(min=32, max=86400), CappedRuleSetCheckpointRequiredExternalRefRule(message="capped rule set checkpoint needs this field"), CappedRuleSetCheckpointRequiredCodeRule(message="capped rule set checkpoint needs a value")],
    )


class CappedRuleSetCheckpointStore(Protocol):
    """Keeps capped rule set checkpoints by code."""

    def find(self, code: str) -> CappedRuleSetCheckpoint | None: ...

    def save(self, item: CappedRuleSetCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedRuleSetCheckpoint]: ...


@dataclass
class MemoryCappedRuleSetCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedRuleSetCheckpoint]
    order: list[str]

    def find(self, code: str) -> CappedRuleSetCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedRuleSetCheckpoint) -> None:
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

    def list(self) -> list[CappedRuleSetCheckpoint]:
        out: list[CappedRuleSetCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_rule_set_checkpoint_store() -> CappedRuleSetCheckpointStore:
    return MemoryCappedRuleSetCheckpointStore(items={}, order=[])


@dataclass
class CachedCappedRuleSetCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedRuleSetCheckpointStore
    entries: dict[str, CappedRuleSetCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedRuleSetCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedRuleSetCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedRuleSetCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedRuleSetCheckpoint]:
        return self.inner.list()


def new_cached_capped_rule_set_checkpoint_store(
    inner: MemoryCappedRuleSetCheckpointStore,
    ttl: int,
    clock: Clock,
) -> CappedRuleSetCheckpointStore:
    return CachedCappedRuleSetCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedRuleSetCheckpointQuery:
    """Selects capped rule set checkpoints. Empty fields match all."""

    name: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedRuleSetCheckpoint) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedRuleSetCheckpoint]) -> list[CappedRuleSetCheckpoint]:
        matched: list[CappedRuleSetCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_rule_set_checkpoints(
    store: CappedRuleSetCheckpointStore,
    query: CappedRuleSetCheckpointQuery,
) -> list[CappedRuleSetCheckpoint]:
    return query.apply(store.list())


@dataclass
class CappedRuleSetCheckpointReport:
    """Totals of capped rule set checkpoints by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_capped_rule_set_checkpoint_report(
    title: str,
    items: list[CappedRuleSetCheckpoint],
    clock: Clock,
) -> CappedRuleSetCheckpointReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_value()
        counts[key] = counts.get(key, 0) + 1
    return CappedRuleSetCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CappedRuleSetCheckpointService:
    """Moves capped rule set checkpoints through their life cycle and keeps a journal of what it did."""

    store: CappedRuleSetCheckpointStore
    validator: CappedRuleSetCheckpointValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped rule set checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedRuleSetCheckpointStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped rule set checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedRuleSetCheckpointStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_capped_rule_set_checkpoint_service(
    store: CappedRuleSetCheckpointStore,
    clock: Clock,
) -> CappedRuleSetCheckpointService:
    return CappedRuleSetCheckpointService(
        store=store,
        validator=default_capped_rule_set_checkpoint_validator(),
        clock=clock,
        journal=[],
    )


def capped_rule_set_checkpoint_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def capped_rule_set_checkpoint_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 49659.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 49659.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_capped_rule_set_checkpoint_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def capped_rule_set_checkpoint_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600
