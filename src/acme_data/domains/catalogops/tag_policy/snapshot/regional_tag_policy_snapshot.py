"""Regional tag policy snapshots: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RegionalTagPolicySnapshotStatus(StrEnum):
    """Where a regional tag policy snapshot is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RegionalTagPolicySnapshot:
    """The record of a regional tag policy snapshot and its current status."""

    code: str
    name: str
    accuracy: float
    sequence: int
    cost: float
    drift: float
    status: RegionalTagPolicySnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalTagPolicySnapshotStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RegionalTagPolicySnapshotStatus) -> bool:
        match self.status:
            case RegionalTagPolicySnapshotStatus.PROPOSED:
                match next_:
                    case RegionalTagPolicySnapshotStatus.REJECTED | RegionalTagPolicySnapshotStatus.WITHDRAWN:
                        return True
                return False
            case RegionalTagPolicySnapshotStatus.APPROVED:
                match next_:
                    case RegionalTagPolicySnapshotStatus.REJECTED | RegionalTagPolicySnapshotStatus.WITHDRAWN:
                        return True
                return False
            case RegionalTagPolicySnapshotStatus.REJECTED:
                match next_:
                    case RegionalTagPolicySnapshotStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalTagPolicySnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional tag policy snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'regional tag policy snapshot'} {self.code}"

    def adjusted_total(self) -> float:
        return round(float(self.sequence) - self.drift, 2)

    def copy(self) -> RegionalTagPolicySnapshot:
        return RegionalTagPolicySnapshot(
            code=self.code,
            name=self.name,
            accuracy=self.accuracy,
            sequence=self.sequence,
            cost=self.cost,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_regional_tag_policy_snapshot(code: str, name: str) -> RegionalTagPolicySnapshot:
    """Starts a regional tag policy snapshot in status proposed."""
    return RegionalTagPolicySnapshot(
        code=code,
        name=name,
        accuracy=0.0,
        sequence=0,
        cost=0.0,
        drift=0.0,
        status=RegionalTagPolicySnapshotStatus.PROPOSED,
    )


class RegionalTagPolicySnapshotRule(Protocol):
    """A rule a regional tag policy snapshot must pass. Check returns its problems, or none."""

    def check(self, item: RegionalTagPolicySnapshot) -> list[str]: ...


@dataclass
class RegionalTagPolicySnapshotCodeLengthRule:
    max_length: int

    def check(self, item: RegionalTagPolicySnapshot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalTagPolicySnapshotSequenceRangeRule:
    min: int
    max: int

    def check(self, item: RegionalTagPolicySnapshot) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalTagPolicySnapshotRequiredCodeRule:
    message: str

    def check(self, item: RegionalTagPolicySnapshot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalTagPolicySnapshotCostRangeRule:
    min: float
    max: float

    def check(self, item: RegionalTagPolicySnapshot) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalTagPolicySnapshotValidator:
    """Runs every rule of a regional tag policy snapshot."""

    rules: list[RegionalTagPolicySnapshotRule]

    def validate(self, item: RegionalTagPolicySnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalTagPolicySnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalTagPolicySnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_tag_policy_snapshot_validator() -> RegionalTagPolicySnapshotValidator:
    return RegionalTagPolicySnapshotValidator(
        rules=[RegionalTagPolicySnapshotCodeLengthRule(max_length=16), RegionalTagPolicySnapshotSequenceRangeRule(min=3600, max=86400), RegionalTagPolicySnapshotRequiredCodeRule(message="regional tag policy snapshot needs this field"), RegionalTagPolicySnapshotCostRangeRule(min=4.6, max=911.9)],
    )


class RegionalTagPolicySnapshotStore(Protocol):
    """Keeps regional tag policy snapshots by code."""

    def find(self, code: str) -> RegionalTagPolicySnapshot | None: ...

    def save(self, item: RegionalTagPolicySnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalTagPolicySnapshot]: ...


@dataclass
class MemoryRegionalTagPolicySnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalTagPolicySnapshot]
    order: list[str]

    def find(self, code: str) -> RegionalTagPolicySnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalTagPolicySnapshot) -> None:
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

    def list(self) -> list[RegionalTagPolicySnapshot]:
        out: list[RegionalTagPolicySnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_tag_policy_snapshot_store() -> RegionalTagPolicySnapshotStore:
    return MemoryRegionalTagPolicySnapshotStore(items={}, order=[])


@dataclass
class CachedRegionalTagPolicySnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalTagPolicySnapshotStore
    entries: dict[str, RegionalTagPolicySnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalTagPolicySnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalTagPolicySnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalTagPolicySnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalTagPolicySnapshot]:
        return self.inner.list()


def new_cached_regional_tag_policy_snapshot_store(
    inner: MemoryRegionalTagPolicySnapshotStore,
    ttl: int,
    clock: Clock,
) -> RegionalTagPolicySnapshotStore:
    return CachedRegionalTagPolicySnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalTagPolicySnapshotQuery:
    """Selects regional tag policy snapshots. Empty fields match all."""

    name: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalTagPolicySnapshot) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalTagPolicySnapshot]) -> list[RegionalTagPolicySnapshot]:
        matched: list[RegionalTagPolicySnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_tag_policy_snapshots(
    store: RegionalTagPolicySnapshotStore,
    query: RegionalTagPolicySnapshotQuery,
) -> list[RegionalTagPolicySnapshot]:
    return query.apply(store.list())


class RegionalTagPolicySnapshotFactor(Protocol):
    """One step of the regional tag policy snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalTagPolicySnapshot, value: float) -> float: ...


@dataclass
class TieredRegionalTagPolicySnapshotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalTagPolicySnapshot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class NameRegionalTagPolicySnapshotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: RegionalTagPolicySnapshot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapRegionalTagPolicySnapshotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalTagPolicySnapshot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RegionalTagPolicySnapshotEngine:
    """Runs the regional tag policy snapshot steps in order and keeps a trace of each."""

    steps: list[RegionalTagPolicySnapshotFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RegionalTagPolicySnapshot) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[RegionalTagPolicySnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_regional_tag_policy_snapshot_engine() -> RegionalTagPolicySnapshotEngine:
    return RegionalTagPolicySnapshotEngine(
        steps=[TieredRegionalTagPolicySnapshotAdjuster(bounds=[804.0, 3352.0, 3747.0, 7084.0], rates=[1.13, 1.0, 1.17, 0.86]), NameRegionalTagPolicySnapshotAdjuster(factors={"online": 1.1, "south": 1.36}), CapRegionalTagPolicySnapshotAdjuster(cap=22911.0)],
        trace=[],
        floor=4.1,
        ceiling=78529.2,
    )


@dataclass
class RegionalTagPolicySnapshotReport:
    """Totals of regional tag policy snapshots by name."""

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


def build_regional_tag_policy_snapshot_report(
    title: str,
    items: list[RegionalTagPolicySnapshot],
    clock: Clock,
) -> RegionalTagPolicySnapshotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return RegionalTagPolicySnapshotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_regional_tag_policy_snapshot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def regional_tag_policy_snapshot_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_regional_tag_policy_snapshot(score: float) -> str:
    """Names the band a regional tag policy snapshot score falls in."""
    if score < 27.0:
        return "ok"
    if score < 33.8:
        return "watch"
    if score < 47.1:
        return "minimal"
    return "elevated"


def regional_tag_policy_snapshot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60
