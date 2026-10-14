"""Storage tier targets: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StorageTierTargetStatus(StrEnum):
    """Where a storage tier target is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class StorageTierTarget:
    """A storage tier target as the storage tier team keeps it."""

    code: str
    title: str
    threshold: float
    updated_at: int
    margin: float
    drift: float
    owner_team: str
    status: StorageTierTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StorageTierTargetStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: StorageTierTargetStatus) -> bool:
        match self.status:
            case StorageTierTargetStatus.IDLE:
                match next_:
                    case StorageTierTargetStatus.READY:
                        return True
                return False
            case StorageTierTargetStatus.WARMING:
                match next_:
                    case StorageTierTargetStatus.STOPPED:
                        return True
                return False
            case StorageTierTargetStatus.READY:
                match next_:
                    case StorageTierTargetStatus.DRAINING | StorageTierTargetStatus.STOPPED:
                        return True
                return False
            case StorageTierTargetStatus.DRAINING:
                match next_:
                    case StorageTierTargetStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: StorageTierTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"storage tier target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'storage tier target'} {self.code}"

    def net_exposure(self) -> float:
        return round(self.margin + self.threshold, 2)

    def copy(self) -> StorageTierTarget:
        return StorageTierTarget(
            code=self.code,
            title=self.title,
            threshold=self.threshold,
            updated_at=self.updated_at,
            margin=self.margin,
            drift=self.drift,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_storage_tier_target(code: str, title: str) -> StorageTierTarget:
    """Starts a storage tier target in status idle."""
    return StorageTierTarget(
        code=code,
        title=title,
        threshold=0.0,
        updated_at=0,
        margin=0.0,
        drift=0.0,
        owner_team="",
        status=StorageTierTargetStatus.IDLE,
    )


class StorageTierTargetRule(Protocol):
    """A rule a storage tier target must pass. Check returns its problems, or none."""

    def check(self, item: StorageTierTarget) -> list[str]: ...


@dataclass
class StorageTierTargetCodePrefixRule:
    prefix: str

    def check(self, item: StorageTierTarget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StorageTierTargetOwnerTeamLengthRule:
    max_length: int

    def check(self, item: StorageTierTarget) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StorageTierTargetRequiredOwnerTeamRule:
    message: str

    def check(self, item: StorageTierTarget) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class StorageTierTargetValidator:
    """Runs every rule of a storage tier target."""

    rules: list[StorageTierTargetRule]

    def validate(self, item: StorageTierTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StorageTierTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StorageTierTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_storage_tier_target_validator() -> StorageTierTargetValidator:
    return StorageTierTargetValidator(
        rules=[StorageTierTargetCodePrefixRule(prefix="X"), StorageTierTargetOwnerTeamLengthRule(max_length=3600), StorageTierTargetRequiredOwnerTeamRule(message="storage tier target needs this field")],
    )


class StorageTierTargetStore(Protocol):
    """Keeps storage tier targets by code."""

    def find(self, code: str) -> StorageTierTarget | None: ...

    def save(self, item: StorageTierTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StorageTierTarget]: ...


@dataclass
class MemoryStorageTierTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StorageTierTarget]
    order: list[str]

    def find(self, code: str) -> StorageTierTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StorageTierTarget) -> None:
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

    def list(self) -> list[StorageTierTarget]:
        out: list[StorageTierTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_storage_tier_target_store() -> StorageTierTargetStore:
    return MemoryStorageTierTargetStore(items={}, order=[])


@dataclass
class CachedStorageTierTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStorageTierTargetStore
    entries: dict[str, StorageTierTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StorageTierTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StorageTierTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StorageTierTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StorageTierTarget]:
        return self.inner.list()


def new_cached_storage_tier_target_store(
    inner: MemoryStorageTierTargetStore,
    ttl: int,
    clock: Clock,
) -> StorageTierTargetStore:
    return CachedStorageTierTargetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StorageTierTargetQuery:
    """Selects storage tier targets. Empty fields match all."""

    owner_team: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: StorageTierTarget) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StorageTierTarget]) -> list[StorageTierTarget]:
        matched: list[StorageTierTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_storage_tier_targets(
    store: StorageTierTargetStore,
    query: StorageTierTargetQuery,
) -> list[StorageTierTarget]:
    return query.apply(store.list())


class StorageTierTargetStep(Protocol):
    """One step of the storage tier target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StorageTierTarget, value: float) -> float: ...


@dataclass
class FlaggedStorageTierTargetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StorageTierTarget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingStorageTierTargetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StorageTierTarget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapStorageTierTargetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StorageTierTarget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredStorageTierTargetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StorageTierTarget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class StorageTierTargetUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: StorageTierTarget, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class OwnerTeamStorageTierTargetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: StorageTierTarget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class StorageTierTargetEngine:
    """Runs the storage tier target steps in order and keeps a trace of each."""

    steps: list[StorageTierTargetStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: StorageTierTarget) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StorageTierTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_storage_tier_target_engine(flags: Registry) -> StorageTierTargetEngine:
    return StorageTierTargetEngine(
        steps=[FlaggedStorageTierTargetAdjuster(flags=flags, flag="storage-tier-target-seasonal", percent=-5.9), RoundingStorageTierTargetAdjuster(step=0.5), CapStorageTierTargetAdjuster(cap=25637.0), TieredStorageTierTargetAdjuster(bounds=[827.0, 4469.0, 9819.0], rates=[1.08, 1.05, 0.92]), StorageTierTargetUpdatedAtOffsetAdjuster(weight=0.31), OwnerTeamStorageTierTargetAdjuster(factors={"west": 1.11, "east": 0.71})],
        trace=[],
        floor=4.8,
        ceiling=49543.9,
    )


@dataclass
class StorageTierTargetView:
    """How screens and exports show a storage tier target."""

    code: str
    title: str
    threshold: str
    updated_at: str
    margin: str
    drift_text: str
    owner_team: str
    status_label: str


def to_storage_tier_target_view(item: StorageTierTarget) -> StorageTierTargetView:
    return StorageTierTargetView(
        code=item.code,
        title=item.title,
        threshold=format(item.threshold, ".2f"),
        updated_at=str(item.updated_at),
        margin=format(item.margin, ".2f"),
        drift_text=format(item.drift, ".2f"),
        owner_team=item.owner_team,
        status_label=f"{item.status}".upper(),
    )


def to_storage_tier_target_views(items: list[StorageTierTarget]) -> list[StorageTierTargetView]:
    views: list[StorageTierTargetView] = []
    for item in items:
        views.append(to_storage_tier_target_view(item))
    return views


def sum_storage_tier_target_view(view: StorageTierTargetView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_updated_at = int(view.updated_at)
    parsed_margin = float(view.margin)
    return parsed_threshold + float(parsed_updated_at) + parsed_margin


@dataclass
class StorageTierTargetReport:
    """Totals of storage tier targets by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_storage_tier_target_report(
    title: str,
    items: list[StorageTierTarget],
    clock: Clock,
) -> StorageTierTargetReport:
    groups: dict[str, list[StorageTierTarget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StorageTierTarget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_exposure()), 2)
        counts[key] = len(members)
    return StorageTierTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StorageTierTargetManager:
    """Moves storage tier targets through their life cycle and keeps a journal of what it did."""

    store: StorageTierTargetStore
    validator: StorageTierTargetValidator
    clock: Clock
    journal: list[str]
    engine: StorageTierTargetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"storage tier target {code} not found")
        self.validator.require_valid(item)
        item.move_to(StorageTierTargetStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"storage tier target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StorageTierTargetStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"storage tier target {code} not found")
        result = self.engine.compute(item)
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


def new_storage_tier_target_manager(
    store: StorageTierTargetStore,
    clock: Clock,
    flags: Registry,
) -> StorageTierTargetManager:
    return StorageTierTargetManager(
        store=store,
        validator=default_storage_tier_target_validator(),
        clock=clock,
        journal=[],
        engine=default_storage_tier_target_engine(flags),
    )


def storage_tier_target_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def probe_storage_tier_target() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("storage-tier-target")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
