"""Partition plan bundles: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PartitionPlanBundleStatus(StrEnum):
    """Where a partition plan bundle is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PartitionPlanBundle:
    """A partition plan bundle. Its code is unique within a tenant."""

    code: str
    title: str
    approved: bool
    owner_id: str
    updated_at: int
    null_ratio: float
    partition: str
    status: PartitionPlanBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PartitionPlanBundleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PartitionPlanBundleStatus) -> bool:
        match self.status:
            case PartitionPlanBundleStatus.OPEN:
                return next_ == PartitionPlanBundleStatus.IN_REVIEW
            case PartitionPlanBundleStatus.IN_REVIEW:
                return next_ == PartitionPlanBundleStatus.RESOLVED or next_ == PartitionPlanBundleStatus.ARCHIVED
            case PartitionPlanBundleStatus.RESOLVED:
                return next_ == PartitionPlanBundleStatus.REOPENED
            case PartitionPlanBundleStatus.REOPENED:
                match next_:
                    case PartitionPlanBundleStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: PartitionPlanBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"partition plan bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'partition plan bundle'} {self.code}"

    def projected_exposure(self) -> float:
        return round(float(self.updated_at) + self.null_ratio, 2)

    def copy(self) -> PartitionPlanBundle:
        return PartitionPlanBundle(
            code=self.code,
            title=self.title,
            approved=self.approved,
            owner_id=self.owner_id,
            updated_at=self.updated_at,
            null_ratio=self.null_ratio,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_partition_plan_bundle(code: str, title: str) -> PartitionPlanBundle:
    """Starts a partition plan bundle in status open."""
    return PartitionPlanBundle(
        code=code,
        title=title,
        approved=False,
        owner_id="",
        updated_at=0,
        null_ratio=0.0,
        partition="",
        status=PartitionPlanBundleStatus.OPEN,
    )


class PartitionPlanBundleRule(Protocol):
    """A rule a partition plan bundle must pass. Check returns its problems, or none."""

    def check(self, item: PartitionPlanBundle) -> list[str]: ...


@dataclass
class PartitionPlanBundleRequiredCodeRule:
    message: str

    def check(self, item: PartitionPlanBundle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PartitionPlanBundleNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: PartitionPlanBundle) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PartitionPlanBundleRequiredPartitionRule:
    message: str

    def check(self, item: PartitionPlanBundle) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class PartitionPlanBundleValidator:
    """Runs every rule of a partition plan bundle."""

    rules: list[PartitionPlanBundleRule]

    def validate(self, item: PartitionPlanBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PartitionPlanBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PartitionPlanBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_partition_plan_bundle_validator() -> PartitionPlanBundleValidator:
    return PartitionPlanBundleValidator(
        rules=[PartitionPlanBundleRequiredCodeRule(message="partition plan bundle needs an entry"), PartitionPlanBundleNullRatioRangeRule(min=10.0, max=4405.0), PartitionPlanBundleRequiredPartitionRule(message="partition plan bundle needs an entry")],
    )


class PartitionPlanBundleStore(Protocol):
    """Keeps partition plan bundles by code."""

    def find(self, code: str) -> PartitionPlanBundle | None: ...

    def save(self, item: PartitionPlanBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PartitionPlanBundle]: ...


@dataclass
class MemoryPartitionPlanBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PartitionPlanBundle]
    order: list[str]

    def find(self, code: str) -> PartitionPlanBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PartitionPlanBundle) -> None:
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

    def list(self) -> list[PartitionPlanBundle]:
        out: list[PartitionPlanBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_partition_plan_bundle_store() -> PartitionPlanBundleStore:
    return MemoryPartitionPlanBundleStore(items={}, order=[])


@dataclass
class CachedPartitionPlanBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPartitionPlanBundleStore
    entries: dict[str, PartitionPlanBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PartitionPlanBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PartitionPlanBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PartitionPlanBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PartitionPlanBundle]:
        return self.inner.list()


def new_cached_partition_plan_bundle_store(
    inner: MemoryPartitionPlanBundleStore,
    ttl: int,
    clock: Clock,
) -> PartitionPlanBundleStore:
    return CachedPartitionPlanBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PartitionPlanBundleQuery:
    """Selects partition plan bundles. Empty fields match all."""

    title: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: PartitionPlanBundle) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PartitionPlanBundle]) -> list[PartitionPlanBundle]:
        matched: list[PartitionPlanBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_partition_plan_bundles(
    store: PartitionPlanBundleStore,
    query: PartitionPlanBundleQuery,
) -> list[PartitionPlanBundle]:
    return query.apply(store.list())


class PartitionPlanBundleFactor(Protocol):
    """One step of the partition plan bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PartitionPlanBundle, value: float) -> float: ...


@dataclass
class TitlePartitionPlanBundleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: PartitionPlanBundle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumPartitionPlanBundleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PartitionPlanBundle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredPartitionPlanBundleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PartitionPlanBundle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingPartitionPlanBundleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PartitionPlanBundle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedPartitionPlanBundleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PartitionPlanBundle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PartitionPlanBundleEngine:
    """Runs the partition plan bundle steps in order and keeps a trace of each."""

    steps: list[PartitionPlanBundleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PartitionPlanBundle) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PartitionPlanBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_partition_plan_bundle_engine(flags: Registry) -> PartitionPlanBundleEngine:
    return PartitionPlanBundleEngine(
        steps=[TitlePartitionPlanBundleAdjuster(factors={"west": 1.21, "retail": 0.97, "south": 1.39}), MinimumPartitionPlanBundleAdjuster(minimum=25.1), TieredPartitionPlanBundleAdjuster(bounds=[628.0, 8577.0], rates=[1.01, 0.86]), RoundingPartitionPlanBundleAdjuster(step=5.0), FlaggedPartitionPlanBundleAdjuster(flags=flags, flag="partition-plan-bundle-tiered", percent=2.7)],
        trace=[],
        floor=4.4,
        ceiling=67673.2,
    )


@dataclass
class PartitionPlanBundleReport:
    """Totals of partition plan bundles by title."""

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


def build_partition_plan_bundle_report(
    title: str,
    items: list[PartitionPlanBundle],
    clock: Clock,
) -> PartitionPlanBundleReport:
    groups: dict[str, list[PartitionPlanBundle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PartitionPlanBundle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return PartitionPlanBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PartitionPlanBundleDesk:
    """Moves partition plan bundles through their life cycle and keeps a journal of what it did."""

    store: PartitionPlanBundleStore
    validator: PartitionPlanBundleValidator
    clock: Clock
    journal: list[str]
    engine: PartitionPlanBundleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan bundle {code} not found")
        self.validator.require_valid(item)
        item.move_to(PartitionPlanBundleStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan bundle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PartitionPlanBundleStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan bundle {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_partition_plan_bundle_desk(
    store: PartitionPlanBundleStore,
    clock: Clock,
    flags: Registry,
) -> PartitionPlanBundleDesk:
    return PartitionPlanBundleDesk(
        store=store,
        validator=default_partition_plan_bundle_validator(),
        clock=clock,
        journal=[],
        engine=default_partition_plan_bundle_engine(flags),
    )


def probe_partition_plan_bundle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("partition-plan-bundle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def partition_plan_bundle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 98954.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 98954.0:
            break
        spent += amount
        accepted += 1
    return accepted


def partition_plan_bundle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.08
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
