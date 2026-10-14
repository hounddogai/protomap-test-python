"""Primary replay rollups: the record, its validation rules, stores, calculation, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.schema.claim.schema_record import SchemaRecord, classify_schema_record
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryReplayRollupStatus(StrEnum):
    """Where a primary replay rollup is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PrimaryReplayRollup:
    """The record of a primary replay rollup and its current status."""

    code: str
    name: str
    freshness_hours: int
    drift: float
    segment: str
    column: str
    locale: str
    partition: str
    version: int
    starts_at: int
    approved: bool
    status: PrimaryReplayRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryReplayRollupStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PrimaryReplayRollupStatus) -> bool:
        match self.status:
            case PrimaryReplayRollupStatus.CREATED:
                match next_:
                    case PrimaryReplayRollupStatus.PUBLISHED | PrimaryReplayRollupStatus.RETIRED:
                        return True
                return False
            case PrimaryReplayRollupStatus.VALIDATED:
                match next_:
                    case PrimaryReplayRollupStatus.PUBLISHED:
                        return True
                return False
            case PrimaryReplayRollupStatus.PUBLISHED:
                match next_:
                    case PrimaryReplayRollupStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryReplayRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary replay rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{'primary replay rollup'} {self.code}"

    def projected_volume(self) -> float:
        return round(self.drift * float(self.starts_at), 2)

    def copy(self) -> PrimaryReplayRollup:
        return PrimaryReplayRollup(
            code=self.code,
            name=self.name,
            freshness_hours=self.freshness_hours,
            drift=self.drift,
            segment=self.segment,
            column=self.column,
            locale=self.locale,
            partition=self.partition,
            version=self.version,
            starts_at=self.starts_at,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_primary_replay_rollup(code: str, name: str) -> PrimaryReplayRollup:
    """Starts a primary replay rollup in status created."""
    return PrimaryReplayRollup(
        code=code,
        name=name,
        freshness_hours=0,
        drift=0.0,
        segment="",
        column="",
        locale="",
        partition="",
        version=0,
        starts_at=0,
        approved=False,
        status=PrimaryReplayRollupStatus.CREATED,
    )


class PrimaryReplayRollupRule(Protocol):
    """A rule a primary replay rollup must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryReplayRollup) -> list[str]: ...


@dataclass
class PrimaryReplayRollupRequiredSegmentRule:
    message: str

    def check(self, item: PrimaryReplayRollup) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryReplayRollupRequiredCodeRule:
    message: str

    def check(self, item: PrimaryReplayRollup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryReplayRollupCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryReplayRollup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryReplayRollupStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryReplayRollup) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryReplayRollupApprovedGuardRule:
    limit: int

    def check(self, item: PrimaryReplayRollup) -> list[str]:
        if item.approved and item.freshness_hours > self.limit:
            return [f"freshness hours {item.freshness_hours} exceeds {self.limit} while approved"]
        return []


@dataclass
class PrimaryReplayRollupValidator:
    """Runs every rule of a primary replay rollup."""

    rules: list[PrimaryReplayRollupRule]

    def validate(self, item: PrimaryReplayRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryReplayRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryReplayRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_replay_rollup_validator() -> PrimaryReplayRollupValidator:
    return PrimaryReplayRollupValidator(
        rules=[PrimaryReplayRollupRequiredSegmentRule(message="primary replay rollup needs this field"), PrimaryReplayRollupRequiredCodeRule(message="primary replay rollup needs this field"), PrimaryReplayRollupCodePrefixRule(prefix="OPS"), PrimaryReplayRollupStartsAtRangeRule(min=32, max=80), PrimaryReplayRollupApprovedGuardRule(limit=86400)],
    )


class PrimaryReplayRollupStore(Protocol):
    """Keeps primary replay rollups by code."""

    def find(self, code: str) -> PrimaryReplayRollup | None: ...

    def save(self, item: PrimaryReplayRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryReplayRollup]: ...


@dataclass
class MemoryPrimaryReplayRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryReplayRollup]
    order: list[str]

    def find(self, code: str) -> PrimaryReplayRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryReplayRollup) -> None:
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

    def list(self) -> list[PrimaryReplayRollup]:
        out: list[PrimaryReplayRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_replay_rollup_store() -> PrimaryReplayRollupStore:
    return MemoryPrimaryReplayRollupStore(items={}, order=[])


@dataclass
class CachedPrimaryReplayRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryReplayRollupStore
    entries: dict[str, PrimaryReplayRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryReplayRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryReplayRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryReplayRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryReplayRollup]:
        return self.inner.list()


def new_cached_primary_replay_rollup_store(
    inner: MemoryPrimaryReplayRollupStore,
    ttl: int,
    clock: Clock,
) -> PrimaryReplayRollupStore:
    return CachedPrimaryReplayRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryReplayRollupQuery:
    """Selects primary replay rollups. Empty fields match all."""

    segment: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryReplayRollup) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryReplayRollup]) -> list[PrimaryReplayRollup]:
        matched: list[PrimaryReplayRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_replay_rollups(
    store: PrimaryReplayRollupStore,
    query: PrimaryReplayRollupQuery,
) -> list[PrimaryReplayRollup]:
    return query.apply(store.list())


class PrimaryReplayRollupStep(Protocol):
    """One step of the primary replay rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryReplayRollup, value: float) -> float: ...


@dataclass
class FlaggedPrimaryReplayRollupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryReplayRollup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SegmentPrimaryReplayRollupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: PrimaryReplayRollup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumPrimaryReplayRollupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryReplayRollup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PrimaryReplayRollupEngine:
    """Runs the primary replay rollup steps in order and keeps a trace of each."""

    steps: list[PrimaryReplayRollupStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PrimaryReplayRollup) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[PrimaryReplayRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_primary_replay_rollup_engine(flags: Registry) -> PrimaryReplayRollupEngine:
    return PrimaryReplayRollupEngine(
        steps=[FlaggedPrimaryReplayRollupAdjuster(flags=flags, flag="primary-replay-rollup-scheduled", percent=-9.9), SegmentPrimaryReplayRollupAdjuster(factors={"east": 0.92, "west": 0.94, "south": 1.01}), MinimumPrimaryReplayRollupAdjuster(minimum=46.6)],
        trace=[],
        floor=1.0,
        ceiling=75914.7,
    )


@dataclass
class PrimaryReplayRollupReport:
    """Totals of primary replay rollups by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_primary_replay_rollup_report(
    title: str,
    items: list[PrimaryReplayRollup],
    clock: Clock,
) -> PrimaryReplayRollupReport:
    groups: dict[str, list[PrimaryReplayRollup]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryReplayRollup] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return PrimaryReplayRollupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimaryReplayRollupManager:
    """Moves primary replay rollups through their life cycle and keeps a journal of what it did."""

    store: PrimaryReplayRollupStore
    validator: PrimaryReplayRollupValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryReplayRollupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary replay rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryReplayRollupStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary replay rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryReplayRollupStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary replay rollup {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_primary_replay_rollup_manager(
    store: PrimaryReplayRollupStore,
    clock: Clock,
    flags: Registry,
) -> PrimaryReplayRollupManager:
    return PrimaryReplayRollupManager(
        store=store,
        validator=default_primary_replay_rollup_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_replay_rollup_engine(flags),
    )


def probe_primary_replay_rollup() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-replay-rollup")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def primary_replay_rollup_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 64490.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 64490.0:
            break
        spent += amount
        accepted += 1
    return accepted


def primary_replay_rollup_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.73
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_schema_records_for_rollup(items: list[SchemaRecord]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_primary_replay_rollups_from_record(items: list[SchemaRecord]) -> list[PrimaryReplayRollup]:
    out: list[PrimaryReplayRollup] = []
    for item in items:
        derived = new_primary_replay_rollup(item.code + "-copy", item.label())
        out.append(derived)
    return out


def compute_primary_replay_rollup(item: PrimaryReplayRollup) -> str:
    return classify_schema_record(item.projected_volume())
