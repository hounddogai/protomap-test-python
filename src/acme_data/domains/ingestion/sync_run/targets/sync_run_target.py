"""Sync run targets: the record, its validation rules, stores, calculation, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.throttle.baseline.legacy_throttle_snapshot import LegacyThrottleSnapshot
from acme_data.domains.ingestion.throttle.baseline.throttle_baseline import classify_throttle_baseline
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SyncRunTargetStatus(StrEnum):
    """Where a sync run target is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class SyncRunTarget:
    """A sync run target. Its code is unique within a tenant."""

    code: str
    label: str
    score: float
    title: str
    accuracy: float
    attempts: int
    grace_days: int
    margin: float
    owner_id: str
    status: SyncRunTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SyncRunTargetStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: SyncRunTargetStatus) -> bool:
        match self.status:
            case SyncRunTargetStatus.CREATED:
                match next_:
                    case SyncRunTargetStatus.VALIDATED | SyncRunTargetStatus.PUBLISHED:
                        return True
                return False
            case SyncRunTargetStatus.VALIDATED:
                return next_ == SyncRunTargetStatus.PUBLISHED or next_ == SyncRunTargetStatus.RETIRED
            case SyncRunTargetStatus.PUBLISHED:
                match next_:
                    case SyncRunTargetStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: SyncRunTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"sync run target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_load(self) -> float:
        return round(float(self.grace_days) * self.accuracy, 2)

    def copy(self) -> SyncRunTarget:
        return SyncRunTarget(
            code=self.code,
            label=self.label,
            score=self.score,
            title=self.title,
            accuracy=self.accuracy,
            attempts=self.attempts,
            grace_days=self.grace_days,
            margin=self.margin,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_sync_run_target(code: str, label: str) -> SyncRunTarget:
    """Starts a sync run target in status created."""
    return SyncRunTarget(
        code=code,
        label=label,
        score=0.0,
        title="",
        accuracy=0.0,
        attempts=0,
        grace_days=0,
        margin=0.0,
        owner_id="",
        status=SyncRunTargetStatus.CREATED,
    )


class SyncRunTargetRule(Protocol):
    """A rule a sync run target must pass. Check returns its problems, or none."""

    def check(self, item: SyncRunTarget) -> list[str]: ...


@dataclass
class SyncRunTargetRequiredCodeRule:
    message: str

    def check(self, item: SyncRunTarget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SyncRunTargetAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: SyncRunTarget) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SyncRunTargetOwnerIdLengthRule:
    max_length: int

    def check(self, item: SyncRunTarget) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SyncRunTargetGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: SyncRunTarget) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class SyncRunTargetLabelLengthRule:
    max_length: int

    def check(self, item: SyncRunTarget) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SyncRunTargetCodeLengthRule:
    max_length: int

    def check(self, item: SyncRunTarget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SyncRunTargetValidator:
    """Runs every rule of a sync run target."""

    rules: list[SyncRunTargetRule]

    def validate(self, item: SyncRunTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SyncRunTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SyncRunTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_sync_run_target_validator() -> SyncRunTargetValidator:
    return SyncRunTargetValidator(
        rules=[SyncRunTargetRequiredCodeRule(message="sync run target needs an entry"), SyncRunTargetAccuracyRangeRule(min=8.1, max=4788.8), SyncRunTargetOwnerIdLengthRule(max_length=64), SyncRunTargetGraceDaysRangeRule(min=1000, max=1000), SyncRunTargetLabelLengthRule(max_length=120), SyncRunTargetCodeLengthRule(max_length=120)],
    )


class SyncRunTargetStore(Protocol):
    """Keeps sync run targets by code."""

    def find(self, code: str) -> SyncRunTarget | None: ...

    def save(self, item: SyncRunTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SyncRunTarget]: ...


@dataclass
class MemorySyncRunTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SyncRunTarget]
    order: list[str]

    def find(self, code: str) -> SyncRunTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SyncRunTarget) -> None:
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

    def list(self) -> list[SyncRunTarget]:
        out: list[SyncRunTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_sync_run_target_store() -> SyncRunTargetStore:
    return MemorySyncRunTargetStore(items={}, order=[])


@dataclass
class CachedSyncRunTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySyncRunTargetStore
    entries: dict[str, SyncRunTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SyncRunTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SyncRunTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SyncRunTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SyncRunTarget]:
        return self.inner.list()


def new_cached_sync_run_target_store(inner: MemorySyncRunTargetStore, ttl: int, clock: Clock) -> SyncRunTargetStore:
    return CachedSyncRunTargetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SyncRunTargetQuery:
    """Selects sync run targets. Empty fields match all."""

    label: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: SyncRunTarget) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SyncRunTarget]) -> list[SyncRunTarget]:
        matched: list[SyncRunTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_sync_run_targets(store: SyncRunTargetStore, query: SyncRunTargetQuery) -> list[SyncRunTarget]:
    return query.apply(store.list())


class SyncRunTargetFactor(Protocol):
    """One step of the sync run target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SyncRunTarget, value: float) -> float: ...


@dataclass
class MinimumSyncRunTargetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SyncRunTarget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapSyncRunTargetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SyncRunTarget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentSyncRunTargetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SyncRunTarget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingSyncRunTargetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SyncRunTarget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredSyncRunTargetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SyncRunTarget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LabelSyncRunTargetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: SyncRunTarget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class SyncRunTargetEngine:
    """Runs the sync run target steps in order and keeps a trace of each."""

    steps: list[SyncRunTargetFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SyncRunTarget) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SyncRunTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_sync_run_target_engine() -> SyncRunTargetEngine:
    return SyncRunTargetEngine(
        steps=[MinimumSyncRunTargetAdjuster(minimum=17.7), CapSyncRunTargetAdjuster(cap=30907.0), PercentSyncRunTargetAdjuster(percent=23.0), RoundingSyncRunTargetAdjuster(step=0.5), TieredSyncRunTargetAdjuster(bounds=[5085.0, 7569.0, 8057.0], rates=[1.14, 0.98, 1.0]), LabelSyncRunTargetAdjuster(factors={"central": 1.3, "online": 0.72})],
        trace=[],
        floor=3.1,
        ceiling=95822.5,
    )


@dataclass
class SyncRunTargetReport:
    """Totals of sync run targets by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_sync_run_target_report(title: str, items: list[SyncRunTarget], clock: Clock) -> SyncRunTargetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return SyncRunTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SyncRunTargetService:
    """Moves sync run targets through their life cycle and keeps a journal of what it did."""

    store: SyncRunTargetStore
    validator: SyncRunTargetValidator
    clock: Clock
    journal: list[str]
    engine: SyncRunTargetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"sync run target {code} not found")
        self.validator.require_valid(item)
        item.move_to(SyncRunTargetStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"sync run target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SyncRunTargetStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"sync run target {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_sync_run_target_service(store: SyncRunTargetStore, clock: Clock) -> SyncRunTargetService:
    return SyncRunTargetService(
        store=store,
        validator=default_sync_run_target_validator(),
        clock=clock,
        journal=[],
        engine=default_sync_run_target_engine(),
    )


def sync_run_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def classify_sync_run_target(score: float) -> str:
    """Names the band a sync run target score falls in."""
    if score < 75.1:
        return "ok"
    if score < 93.3:
        return "medium"
    return "high"


def sync_run_target_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_legacy_throttle_snapshots_for_target(items: list[LegacyThrottleSnapshot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_sync_run_targets_from_snapshot(items: list[LegacyThrottleSnapshot]) -> list[SyncRunTarget]:
    out: list[SyncRunTarget] = []
    for item in items:
        derived = new_sync_run_target(item.code + "-copy", item.label())
        out.append(derived)
    return out


def merge_sync_run_target(item: SyncRunTarget) -> str:
    return classify_throttle_baseline(item.projected_load())
