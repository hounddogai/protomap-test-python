"""Measure digests: the record, its validation rules, stores, calculation, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.dimension.rollup.dimension_audit import DimensionAudit, dimension_audit_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class MeasureDigestStatus(StrEnum):
    """Where a measure digest is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class MeasureDigest:
    """A measure digest as the measure team keeps it."""

    code: str
    name: str
    reviewer: str
    window_days: int
    freshness_hours: int
    checksum: str
    starts_at: int
    ceiling: float
    status: MeasureDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MeasureDigestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: MeasureDigestStatus) -> bool:
        match self.status:
            case MeasureDigestStatus.PLANNED:
                return next_ == MeasureDigestStatus.COMPLETED
            case MeasureDigestStatus.SCHEDULED:
                return next_ == MeasureDigestStatus.COMPLETED
            case MeasureDigestStatus.IN_PROGRESS:
                return next_ == MeasureDigestStatus.COMPLETED or next_ == MeasureDigestStatus.CANCELLED
            case MeasureDigestStatus.COMPLETED:
                match next_:
                    case MeasureDigestStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: MeasureDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"measure digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'measure digest'} {self.code}"

    def net_load(self) -> float:
        return round(float(self.freshness_hours) * self.ceiling, 2)

    def copy(self) -> MeasureDigest:
        return MeasureDigest(
            code=self.code,
            name=self.name,
            reviewer=self.reviewer,
            window_days=self.window_days,
            freshness_hours=self.freshness_hours,
            checksum=self.checksum,
            starts_at=self.starts_at,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_measure_digest(code: str, name: str) -> MeasureDigest:
    """Starts a measure digest in status planned."""
    return MeasureDigest(
        code=code,
        name=name,
        reviewer="",
        window_days=0,
        freshness_hours=0,
        checksum="",
        starts_at=0,
        ceiling=0.0,
        status=MeasureDigestStatus.PLANNED,
    )


class MeasureDigestRule(Protocol):
    """A rule a measure digest must pass. Check returns its problems, or none."""

    def check(self, item: MeasureDigest) -> list[str]: ...


@dataclass
class MeasureDigestReviewerLengthRule:
    max_length: int

    def check(self, item: MeasureDigest) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MeasureDigestRequiredChecksumRule:
    message: str

    def check(self, item: MeasureDigest) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class MeasureDigestChecksumLengthRule:
    max_length: int

    def check(self, item: MeasureDigest) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MeasureDigestAllowedReviewerRule:
    allowed: list[str]

    def check(self, item: MeasureDigest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.reviewer) in self.allowed:
            return [f"reviewer {item.reviewer} is expired"]
        return []


@dataclass
class MeasureDigestCeilingRangeRule:
    min: float
    max: float

    def check(self, item: MeasureDigest) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class MeasureDigestValidator:
    """Runs every rule of a measure digest."""

    rules: list[MeasureDigestRule]

    def validate(self, item: MeasureDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MeasureDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MeasureDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_measure_digest_validator() -> MeasureDigestValidator:
    return MeasureDigestValidator(
        rules=[MeasureDigestReviewerLengthRule(max_length=3600), MeasureDigestRequiredChecksumRule(message="measure digest needs an entry"), MeasureDigestChecksumLengthRule(max_length=255), MeasureDigestAllowedReviewerRule(allowed=[]), MeasureDigestCeilingRangeRule(min=9.4, max=1552.3)],
    )


class MeasureDigestStore(Protocol):
    """Keeps measure digests by code."""

    def find(self, code: str) -> MeasureDigest | None: ...

    def save(self, item: MeasureDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MeasureDigest]: ...


@dataclass
class MemoryMeasureDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MeasureDigest]
    order: list[str]

    def find(self, code: str) -> MeasureDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MeasureDigest) -> None:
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

    def list(self) -> list[MeasureDigest]:
        out: list[MeasureDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_measure_digest_store() -> MeasureDigestStore:
    return MemoryMeasureDigestStore(items={}, order=[])


@dataclass
class CachedMeasureDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMeasureDigestStore
    entries: dict[str, MeasureDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MeasureDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MeasureDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MeasureDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MeasureDigest]:
        return self.inner.list()


def new_cached_measure_digest_store(inner: MemoryMeasureDigestStore, ttl: int, clock: Clock) -> MeasureDigestStore:
    return CachedMeasureDigestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MeasureDigestQuery:
    """Selects measure digests. Empty fields match all."""

    name: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: MeasureDigest) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MeasureDigest]) -> list[MeasureDigest]:
        matched: list[MeasureDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_measure_digests(store: MeasureDigestStore, query: MeasureDigestQuery) -> list[MeasureDigest]:
    return query.apply(store.list())


class MeasureDigestStep(Protocol):
    """One step of the measure digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MeasureDigest, value: float) -> float: ...


@dataclass
class TieredMeasureDigestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MeasureDigest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentMeasureDigestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MeasureDigest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameMeasureDigestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: MeasureDigest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MeasureDigestEngine:
    """Runs the measure digest steps in order and keeps a trace of each."""

    steps: list[MeasureDigestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: MeasureDigest) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MeasureDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_measure_digest_engine() -> MeasureDigestEngine:
    return MeasureDigestEngine(
        steps=[TieredMeasureDigestAdjuster(bounds=[5155.0, 6975.0, 9259.0, 9872.0], rates=[0.93, 0.93, 0.85, 0.89]), PercentMeasureDigestAdjuster(percent=17.3), NameMeasureDigestAdjuster(factors={"online": 1.12, "west": 1.25})],
        trace=[],
        floor=0.5,
        ceiling=96040.9,
    )


@dataclass
class MeasureDigestReport:
    """Totals of measure digests by name."""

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


def build_measure_digest_report(title: str, items: list[MeasureDigest], clock: Clock) -> MeasureDigestReport:
    groups: dict[str, list[MeasureDigest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[MeasureDigest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_load()), 2)
        counts[key] = len(members)
    return MeasureDigestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class MeasureDigestDesk:
    """Moves measure digests through their life cycle and keeps a journal of what it did."""

    store: MeasureDigestStore
    validator: MeasureDigestValidator
    clock: Clock
    journal: list[str]
    engine: MeasureDigestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure digest {code} not found")
        self.validator.require_valid(item)
        item.move_to(MeasureDigestStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure digest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MeasureDigestStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure digest {code} not found")
        result = self.engine.run(item)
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


def new_measure_digest_desk(store: MeasureDigestStore, clock: Clock) -> MeasureDigestDesk:
    return MeasureDigestDesk(
        store=store,
        validator=default_measure_digest_validator(),
        clock=clock,
        journal=[],
        engine=default_measure_digest_engine(),
    )


def probe_measure_digest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("measure-digest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def measure_digest_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_measure_digest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def measure_digest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.5
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_dimension_audits_for_digest(items: list[DimensionAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_measure_digests_from_audit(items: list[DimensionAudit]) -> list[MeasureDigest]:
    out: list[MeasureDigest] = []
    for item in items:
        derived = new_measure_digest(item.code + "-next", item.label())
        out.append(derived)
    return out


def allocate_measure_digest(item: MeasureDigest) -> float:
    return dimension_audit_weight(6, True)
