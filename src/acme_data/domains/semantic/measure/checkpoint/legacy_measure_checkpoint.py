"""Legacy measure checkpoints: the record, its validation rules, stores, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.cache_entry.agreement.pending_cache_entry_notice import (
    classify_pending_cache_entry_notice,
)
from acme_data.domains.semantic.cache_entry.agreement.seasonal_cache_entry_exception import (
    SeasonalCacheEntryException,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyMeasureCheckpointStatus(StrEnum):
    """Where a legacy measure checkpoint is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LegacyMeasureCheckpoint:
    """A legacy measure checkpoint as the measure team keeps it."""

    code: str
    title: str
    grace_days: int
    notes: str
    version: int
    batch_size: int
    checksum: str
    status: LegacyMeasureCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyMeasureCheckpointStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LegacyMeasureCheckpointStatus) -> bool:
        match self.status:
            case LegacyMeasureCheckpointStatus.NEW:
                return next_ == LegacyMeasureCheckpointStatus.QUEUED or next_ == LegacyMeasureCheckpointStatus.RUNNING
            case LegacyMeasureCheckpointStatus.QUEUED:
                return next_ == LegacyMeasureCheckpointStatus.RUNNING or next_ == LegacyMeasureCheckpointStatus.DONE
            case LegacyMeasureCheckpointStatus.RUNNING:
                return next_ == LegacyMeasureCheckpointStatus.FAILED
            case LegacyMeasureCheckpointStatus.DONE:
                match next_:
                    case LegacyMeasureCheckpointStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyMeasureCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy measure checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'legacy measure checkpoint'} {self.code}"

    def net_load(self) -> float:
        return round(float(self.version) - float(self.batch_size), 2)

    def copy(self) -> LegacyMeasureCheckpoint:
        return LegacyMeasureCheckpoint(
            code=self.code,
            title=self.title,
            grace_days=self.grace_days,
            notes=self.notes,
            version=self.version,
            batch_size=self.batch_size,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_legacy_measure_checkpoint(code: str, title: str) -> LegacyMeasureCheckpoint:
    """Starts a legacy measure checkpoint in status new."""
    return LegacyMeasureCheckpoint(
        code=code,
        title=title,
        grace_days=0,
        notes="",
        version=0,
        batch_size=0,
        checksum="",
        status=LegacyMeasureCheckpointStatus.NEW,
    )


class LegacyMeasureCheckpointRule(Protocol):
    """A rule a legacy measure checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: LegacyMeasureCheckpoint) -> list[str]: ...


@dataclass
class LegacyMeasureCheckpointRequiredCodeRule:
    message: str

    def check(self, item: LegacyMeasureCheckpoint) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyMeasureCheckpointRequiredChecksumRule:
    message: str

    def check(self, item: LegacyMeasureCheckpoint) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyMeasureCheckpointBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: LegacyMeasureCheckpoint) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class LegacyMeasureCheckpointValidator:
    """Runs every rule of a legacy measure checkpoint."""

    rules: list[LegacyMeasureCheckpointRule]

    def validate(self, item: LegacyMeasureCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyMeasureCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyMeasureCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_measure_checkpoint_validator() -> LegacyMeasureCheckpointValidator:
    return LegacyMeasureCheckpointValidator(
        rules=[LegacyMeasureCheckpointRequiredCodeRule(message="legacy measure checkpoint needs a value"), LegacyMeasureCheckpointRequiredChecksumRule(message="legacy measure checkpoint needs a value"), LegacyMeasureCheckpointBatchSizeRangeRule(min=80, max=255)],
    )


class LegacyMeasureCheckpointStore(Protocol):
    """Keeps legacy measure checkpoints by code."""

    def find(self, code: str) -> LegacyMeasureCheckpoint | None: ...

    def save(self, item: LegacyMeasureCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyMeasureCheckpoint]: ...


@dataclass
class MemoryLegacyMeasureCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyMeasureCheckpoint]
    order: list[str]

    def find(self, code: str) -> LegacyMeasureCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyMeasureCheckpoint) -> None:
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

    def list(self) -> list[LegacyMeasureCheckpoint]:
        out: list[LegacyMeasureCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_measure_checkpoint_store() -> LegacyMeasureCheckpointStore:
    return MemoryLegacyMeasureCheckpointStore(items={}, order=[])


@dataclass
class CachedLegacyMeasureCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyMeasureCheckpointStore
    entries: dict[str, LegacyMeasureCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyMeasureCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyMeasureCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyMeasureCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyMeasureCheckpoint]:
        return self.inner.list()


def new_cached_legacy_measure_checkpoint_store(
    inner: MemoryLegacyMeasureCheckpointStore,
    ttl: int,
    clock: Clock,
) -> LegacyMeasureCheckpointStore:
    return CachedLegacyMeasureCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyMeasureCheckpointQuery:
    """Selects legacy measure checkpoints. Empty fields match all."""

    title: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyMeasureCheckpoint) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyMeasureCheckpoint]) -> list[LegacyMeasureCheckpoint]:
        matched: list[LegacyMeasureCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_measure_checkpoints(
    store: LegacyMeasureCheckpointStore,
    query: LegacyMeasureCheckpointQuery,
) -> list[LegacyMeasureCheckpoint]:
    return query.apply(store.list())


@dataclass
class LegacyMeasureCheckpointReport:
    """Totals of legacy measure checkpoints by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_legacy_measure_checkpoint_report(
    title: str,
    items: list[LegacyMeasureCheckpoint],
    clock: Clock,
) -> LegacyMeasureCheckpointReport:
    groups: dict[str, list[LegacyMeasureCheckpoint]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyMeasureCheckpoint] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_load()), 2)
        counts[key] = len(members)
    return LegacyMeasureCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LegacyMeasureCheckpointService:
    """Moves legacy measure checkpoints through their life cycle and keeps a journal of what it did."""

    store: LegacyMeasureCheckpointStore
    validator: LegacyMeasureCheckpointValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy measure checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyMeasureCheckpointStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy measure checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyMeasureCheckpointStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_legacy_measure_checkpoint_service(
    store: LegacyMeasureCheckpointStore,
    clock: Clock,
) -> LegacyMeasureCheckpointService:
    return LegacyMeasureCheckpointService(
        store=store,
        validator=default_legacy_measure_checkpoint_validator(),
        clock=clock,
        journal=[],
    )


def legacy_measure_checkpoint_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 84348.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 84348.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_legacy_measure_checkpoint() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-measure-checkpoint")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def legacy_measure_checkpoint_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_seasonal_cache_entry_exceptions_for_checkpoint(
    items: list[SeasonalCacheEntryException],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_legacy_measure_checkpoints_from_exception(
    items: list[SeasonalCacheEntryException],
) -> list[LegacyMeasureCheckpoint]:
    out: list[LegacyMeasureCheckpoint] = []
    for item in items:
        derived = new_legacy_measure_checkpoint(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def assign_legacy_measure_checkpoint(item: LegacyMeasureCheckpoint) -> str:
    return classify_pending_cache_entry_notice(item.net_load())
