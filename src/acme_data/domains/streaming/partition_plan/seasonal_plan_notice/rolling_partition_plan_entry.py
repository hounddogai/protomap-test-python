"""Rolling partition plan entries: the record, its validation rules, stores, calculation, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.dead_letter.seasonal_letter_audit.pending_dead_letter_override import (
    classify_pending_dead_letter_override,
)
from acme_data.domains.streaming.dead_letter.seasonal_letter_audit.rolling_dead_letter_proposal import (
    RollingDeadLetterProposal,
)
from acme_data.domains.streaming.schema.profile.weighted_schema_checkpoint import (
    WeightedSchemaCheckpoint,
    weighted_schema_checkpoint_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingPartitionPlanEntryStatus(StrEnum):
    """Where a rolling partition plan entry is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RollingPartitionPlanEntry:
    """One rolling partition plan entry, with what the planners need to act on it."""

    code: str
    title: str
    external_ref: str
    job_id: str
    name: str
    starts_at: int
    status: RollingPartitionPlanEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingPartitionPlanEntryStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RollingPartitionPlanEntryStatus) -> bool:
        match self.status:
            case RollingPartitionPlanEntryStatus.NEW:
                return next_ == RollingPartitionPlanEntryStatus.DONE
            case RollingPartitionPlanEntryStatus.QUEUED:
                return next_ == RollingPartitionPlanEntryStatus.RUNNING or next_ == RollingPartitionPlanEntryStatus.FAILED
            case RollingPartitionPlanEntryStatus.RUNNING:
                match next_:
                    case RollingPartitionPlanEntryStatus.DONE:
                        return True
                return False
            case RollingPartitionPlanEntryStatus.DONE:
                match next_:
                    case RollingPartitionPlanEntryStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingPartitionPlanEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling partition plan entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'rolling partition plan entry'} {self.code}"

    def measured_value(self) -> float:
        return float(self.starts_at)

    def copy(self) -> RollingPartitionPlanEntry:
        return RollingPartitionPlanEntry(
            code=self.code,
            title=self.title,
            external_ref=self.external_ref,
            job_id=self.job_id,
            name=self.name,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_rolling_partition_plan_entry(code: str, title: str) -> RollingPartitionPlanEntry:
    """Starts a rolling partition plan entry in status new."""
    return RollingPartitionPlanEntry(
        code=code,
        title=title,
        external_ref="",
        job_id="",
        name="",
        starts_at=0,
        status=RollingPartitionPlanEntryStatus.NEW,
    )


class RollingPartitionPlanEntryRule(Protocol):
    """A rule a rolling partition plan entry must pass. Check returns its problems, or none."""

    def check(self, item: RollingPartitionPlanEntry) -> list[str]: ...


@dataclass
class RollingPartitionPlanEntryJobIdLengthRule:
    max_length: int

    def check(self, item: RollingPartitionPlanEntry) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingPartitionPlanEntryStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: RollingPartitionPlanEntry) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingPartitionPlanEntryRequiredCodeRule:
    message: str

    def check(self, item: RollingPartitionPlanEntry) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingPartitionPlanEntryRequiredTitleRule:
    message: str

    def check(self, item: RollingPartitionPlanEntry) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingPartitionPlanEntryAllowedExternalRefRule:
    allowed: list[str]

    def check(self, item: RollingPartitionPlanEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.external_ref) in self.allowed:
            return [f"external ref {item.external_ref} is out of range"]
        return []


@dataclass
class RollingPartitionPlanEntryValidator:
    """Runs every rule of a rolling partition plan entry."""

    rules: list[RollingPartitionPlanEntryRule]

    def validate(self, item: RollingPartitionPlanEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingPartitionPlanEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingPartitionPlanEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_partition_plan_entry_validator() -> RollingPartitionPlanEntryValidator:
    return RollingPartitionPlanEntryValidator(
        rules=[RollingPartitionPlanEntryJobIdLengthRule(max_length=120), RollingPartitionPlanEntryStartsAtRangeRule(min=64, max=1000), RollingPartitionPlanEntryRequiredCodeRule(message="rolling partition plan entry needs this field"), RollingPartitionPlanEntryRequiredTitleRule(message="rolling partition plan entry needs this field"), RollingPartitionPlanEntryAllowedExternalRefRule(allowed=[])],
    )


class RollingPartitionPlanEntryStore(Protocol):
    """Keeps rolling partition plan entries by code."""

    def find(self, code: str) -> RollingPartitionPlanEntry | None: ...

    def save(self, item: RollingPartitionPlanEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingPartitionPlanEntry]: ...


@dataclass
class MemoryRollingPartitionPlanEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingPartitionPlanEntry]
    order: list[str]

    def find(self, code: str) -> RollingPartitionPlanEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingPartitionPlanEntry) -> None:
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

    def list(self) -> list[RollingPartitionPlanEntry]:
        out: list[RollingPartitionPlanEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_partition_plan_entry_store() -> RollingPartitionPlanEntryStore:
    return MemoryRollingPartitionPlanEntryStore(items={}, order=[])


@dataclass
class CachedRollingPartitionPlanEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingPartitionPlanEntryStore
    entries: dict[str, RollingPartitionPlanEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingPartitionPlanEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingPartitionPlanEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingPartitionPlanEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingPartitionPlanEntry]:
        return self.inner.list()


def new_cached_rolling_partition_plan_entry_store(
    inner: MemoryRollingPartitionPlanEntryStore,
    ttl: int,
    clock: Clock,
) -> RollingPartitionPlanEntryStore:
    return CachedRollingPartitionPlanEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingPartitionPlanEntryQuery:
    """Selects rolling partition plan entries. Empty fields match all."""

    title: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingPartitionPlanEntry) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingPartitionPlanEntry]) -> list[RollingPartitionPlanEntry]:
        matched: list[RollingPartitionPlanEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_partition_plan_entries(
    store: RollingPartitionPlanEntryStore,
    query: RollingPartitionPlanEntryQuery,
) -> list[RollingPartitionPlanEntry]:
    return query.apply(store.list())


class RollingPartitionPlanEntryModifier(Protocol):
    """One step of the rolling partition plan entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingPartitionPlanEntry, value: float) -> float: ...


@dataclass
class FlaggedRollingPartitionPlanEntryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingPartitionPlanEntry, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentRollingPartitionPlanEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingPartitionPlanEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumRollingPartitionPlanEntryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingPartitionPlanEntry, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapRollingPartitionPlanEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingPartitionPlanEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RollingPartitionPlanEntryEngine:
    """Runs the rolling partition plan entry steps in order and keeps a trace of each."""

    steps: list[RollingPartitionPlanEntryModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RollingPartitionPlanEntry) -> float:
        current = item.measured_value()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingPartitionPlanEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_rolling_partition_plan_entry_engine(flags: Registry) -> RollingPartitionPlanEntryEngine:
    return RollingPartitionPlanEntryEngine(
        steps=[FlaggedRollingPartitionPlanEntryAdjuster(flags=flags, flag="rolling-partition-plan-entry-seasonal", percent=0.2), PercentRollingPartitionPlanEntryAdjuster(percent=-6.2), MinimumRollingPartitionPlanEntryAdjuster(minimum=28.0), CapRollingPartitionPlanEntryAdjuster(cap=23321.0)],
        trace=[],
        floor=1.7,
        ceiling=71024.9,
    )


@dataclass
class RollingPartitionPlanEntryReport:
    """Totals of rolling partition plan entries by title."""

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


def build_rolling_partition_plan_entry_report(
    title: str,
    items: list[RollingPartitionPlanEntry],
    clock: Clock,
) -> RollingPartitionPlanEntryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return RollingPartitionPlanEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RollingPartitionPlanEntryManager:
    """Moves rolling partition plan entries through their life cycle and keeps a journal of what it did."""

    store: RollingPartitionPlanEntryStore
    validator: RollingPartitionPlanEntryValidator
    clock: Clock
    journal: list[str]
    engine: RollingPartitionPlanEntryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling partition plan entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingPartitionPlanEntryStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling partition plan entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingPartitionPlanEntryStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling partition plan entry {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_rolling_partition_plan_entry_manager(
    store: RollingPartitionPlanEntryStore,
    clock: Clock,
    flags: Registry,
) -> RollingPartitionPlanEntryManager:
    return RollingPartitionPlanEntryManager(
        store=store,
        validator=default_rolling_partition_plan_entry_validator(),
        clock=clock,
        journal=[],
        engine=default_rolling_partition_plan_entry_engine(flags),
    )


def probe_rolling_partition_plan_entry() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-partition-plan-entry")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def rolling_partition_plan_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 24161.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 24161.0:
            break
        spent += amount
        accepted += 1
    return accepted


def rolling_partition_plan_entry_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def summarize_rolling_dead_letter_proposals_for_entry(items: list[RollingDeadLetterProposal]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_rolling_partition_plan_entries_from_proposal(
    items: list[RollingDeadLetterProposal],
) -> list[RollingPartitionPlanEntry]:
    out: list[RollingPartitionPlanEntry] = []
    for item in items:
        derived = new_rolling_partition_plan_entry(item.code + "-plan", item.label())
        out.append(derived)
    return out


def merge_rolling_partition_plan_entry(item: RollingPartitionPlanEntry) -> str:
    return classify_pending_dead_letter_override(item.measured_value())


def summarize_weighted_schema_checkpoints_for_entry(items: list[WeightedSchemaCheckpoint]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_rolling_partition_plan_entries_from_checkpoint(
    items: list[WeightedSchemaCheckpoint],
) -> list[RollingPartitionPlanEntry]:
    out: list[RollingPartitionPlanEntry] = []
    for item in items:
        derived = new_rolling_partition_plan_entry(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def allocate_rolling_partition_plan_entry(item: RollingPartitionPlanEntry) -> float:
    return weighted_schema_checkpoint_weight(5, True)
