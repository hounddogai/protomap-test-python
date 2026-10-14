"""Capped partition plan snapshots: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedPartitionPlanSnapshotStatus(StrEnum):
    """Where a capped partition plan snapshot is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CappedPartitionPlanSnapshot:
    """A capped partition plan snapshot as the partition plan team keeps it."""

    code: str
    name: str
    region: str
    bytes_scanned: int
    floor_value: float
    threshold: float
    accuracy: float
    category: str
    status: CappedPartitionPlanSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedPartitionPlanSnapshotStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CappedPartitionPlanSnapshotStatus) -> bool:
        match self.status:
            case CappedPartitionPlanSnapshotStatus.PROPOSED:
                return next_ == CappedPartitionPlanSnapshotStatus.APPROVED or next_ == CappedPartitionPlanSnapshotStatus.WITHDRAWN
            case CappedPartitionPlanSnapshotStatus.APPROVED:
                return next_ == CappedPartitionPlanSnapshotStatus.WITHDRAWN
            case CappedPartitionPlanSnapshotStatus.REJECTED:
                match next_:
                    case CappedPartitionPlanSnapshotStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: CappedPartitionPlanSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped partition plan snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'capped partition plan snapshot'} {self.code}"

    def weighted_total(self) -> float:
        return round(self.floor_value * float(self.bytes_scanned), 2)

    def copy(self) -> CappedPartitionPlanSnapshot:
        return CappedPartitionPlanSnapshot(
            code=self.code,
            name=self.name,
            region=self.region,
            bytes_scanned=self.bytes_scanned,
            floor_value=self.floor_value,
            threshold=self.threshold,
            accuracy=self.accuracy,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_capped_partition_plan_snapshot(code: str, name: str) -> CappedPartitionPlanSnapshot:
    """Starts a capped partition plan snapshot in status proposed."""
    return CappedPartitionPlanSnapshot(
        code=code,
        name=name,
        region="",
        bytes_scanned=0,
        floor_value=0.0,
        threshold=0.0,
        accuracy=0.0,
        category="",
        status=CappedPartitionPlanSnapshotStatus.PROPOSED,
    )


class CappedPartitionPlanSnapshotRule(Protocol):
    """A rule a capped partition plan snapshot must pass. Check returns its problems, or none."""

    def check(self, item: CappedPartitionPlanSnapshot) -> list[str]: ...


@dataclass
class CappedPartitionPlanSnapshotFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: CappedPartitionPlanSnapshot) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedPartitionPlanSnapshotAllowedNameRule:
    allowed: list[str]

    def check(self, item: CappedPartitionPlanSnapshot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is inconsistent"]
        return []


@dataclass
class CappedPartitionPlanSnapshotRequiredCategoryRule:
    message: str

    def check(self, item: CappedPartitionPlanSnapshot) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedPartitionPlanSnapshotRequiredRegionRule:
    message: str

    def check(self, item: CappedPartitionPlanSnapshot) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedPartitionPlanSnapshotBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: CappedPartitionPlanSnapshot) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class CappedPartitionPlanSnapshotRequiredCodeRule:
    message: str

    def check(self, item: CappedPartitionPlanSnapshot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedPartitionPlanSnapshotValidator:
    """Runs every rule of a capped partition plan snapshot."""

    rules: list[CappedPartitionPlanSnapshotRule]

    def validate(self, item: CappedPartitionPlanSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedPartitionPlanSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedPartitionPlanSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_partition_plan_snapshot_validator() -> CappedPartitionPlanSnapshotValidator:
    return CappedPartitionPlanSnapshotValidator(
        rules=[CappedPartitionPlanSnapshotFloorValueRangeRule(min=4.9, max=4917.8), CappedPartitionPlanSnapshotAllowedNameRule(allowed=[]), CappedPartitionPlanSnapshotRequiredCategoryRule(message="capped partition plan snapshot needs a value"), CappedPartitionPlanSnapshotRequiredRegionRule(message="capped partition plan snapshot needs a value"), CappedPartitionPlanSnapshotBytesScannedRangeRule(min=120, max=255), CappedPartitionPlanSnapshotRequiredCodeRule(message="capped partition plan snapshot needs a value")],
    )


class CappedPartitionPlanSnapshotStore(Protocol):
    """Keeps capped partition plan snapshots by code."""

    def find(self, code: str) -> CappedPartitionPlanSnapshot | None: ...

    def save(self, item: CappedPartitionPlanSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedPartitionPlanSnapshot]: ...


@dataclass
class MemoryCappedPartitionPlanSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedPartitionPlanSnapshot]
    order: list[str]

    def find(self, code: str) -> CappedPartitionPlanSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedPartitionPlanSnapshot) -> None:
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

    def list(self) -> list[CappedPartitionPlanSnapshot]:
        out: list[CappedPartitionPlanSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_partition_plan_snapshot_store() -> CappedPartitionPlanSnapshotStore:
    return MemoryCappedPartitionPlanSnapshotStore(items={}, order=[])


@dataclass
class CachedCappedPartitionPlanSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedPartitionPlanSnapshotStore
    entries: dict[str, CappedPartitionPlanSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedPartitionPlanSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedPartitionPlanSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedPartitionPlanSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedPartitionPlanSnapshot]:
        return self.inner.list()


def new_cached_capped_partition_plan_snapshot_store(
    inner: MemoryCappedPartitionPlanSnapshotStore,
    ttl: int,
    clock: Clock,
) -> CappedPartitionPlanSnapshotStore:
    return CachedCappedPartitionPlanSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedPartitionPlanSnapshotQuery:
    """Selects capped partition plan snapshots. Empty fields match all."""

    region: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedPartitionPlanSnapshot) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedPartitionPlanSnapshot]) -> list[CappedPartitionPlanSnapshot]:
        matched: list[CappedPartitionPlanSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_partition_plan_snapshots(
    store: CappedPartitionPlanSnapshotStore,
    query: CappedPartitionPlanSnapshotQuery,
) -> list[CappedPartitionPlanSnapshot]:
    return query.apply(store.list())


@dataclass
class CappedPartitionPlanSnapshotReport:
    """Totals of capped partition plan snapshots by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_capped_partition_plan_snapshot_report(
    title: str,
    items: list[CappedPartitionPlanSnapshot],
    clock: Clock,
) -> CappedPartitionPlanSnapshotReport:
    groups: dict[str, list[CappedPartitionPlanSnapshot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CappedPartitionPlanSnapshot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_total()), 2)
        counts[key] = len(members)
    return CappedPartitionPlanSnapshotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CappedPartitionPlanSnapshotCoordinator:
    """Moves capped partition plan snapshots through their life cycle and keeps a journal of what it did."""

    store: CappedPartitionPlanSnapshotStore
    validator: CappedPartitionPlanSnapshotValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped partition plan snapshot {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedPartitionPlanSnapshotStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped partition plan snapshot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedPartitionPlanSnapshotStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_capped_partition_plan_snapshot_coordinator(
    store: CappedPartitionPlanSnapshotStore,
    clock: Clock,
) -> CappedPartitionPlanSnapshotCoordinator:
    return CappedPartitionPlanSnapshotCoordinator(
        store=store,
        validator=default_capped_partition_plan_snapshot_validator(),
        clock=clock,
        journal=[],
    )


def probe_capped_partition_plan_snapshot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-partition-plan-snapshot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_capped_partition_plan_snapshot(score: float) -> str:
    """Names the band a capped partition plan snapshot score falls in."""
    if score < 4.8:
        return "low"
    if score < 21.5:
        return "critical"
    if score < 41.5:
        return "ok"
    if score < 55.8:
        return "minimal"
    return "elevated"


def capped_partition_plan_snapshot_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def merge_capped_partition_plan_snapshot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
