"""Scheduled storage tier milestones: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.storage_tier.ledger.capped_storage_tier_policy import CappedStorageTierPolicy
from acme_data.domains.costops.storage_tier.ledger.storage_tier_reservation import storage_tier_reservation_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ScheduledStorageTierMilestoneStatus(StrEnum):
    """Where a scheduled storage tier milestone is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ScheduledStorageTierMilestone:
    """A scheduled storage tier milestone as the storage tier team keeps it."""

    code: str
    name: str
    ends_at: int
    country: str
    feature_name: str
    status: ScheduledStorageTierMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledStorageTierMilestoneStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ScheduledStorageTierMilestoneStatus) -> bool:
        match self.status:
            case ScheduledStorageTierMilestoneStatus.NEW:
                return next_ == ScheduledStorageTierMilestoneStatus.RUNNING
            case ScheduledStorageTierMilestoneStatus.QUEUED:
                match next_:
                    case ScheduledStorageTierMilestoneStatus.RUNNING:
                        return True
                return False
            case ScheduledStorageTierMilestoneStatus.RUNNING:
                return next_ == ScheduledStorageTierMilestoneStatus.DONE
            case ScheduledStorageTierMilestoneStatus.DONE:
                match next_:
                    case ScheduledStorageTierMilestoneStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledStorageTierMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled storage tier milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def measured_value(self) -> float:
        return float(self.ends_at)

    def copy(self) -> ScheduledStorageTierMilestone:
        return ScheduledStorageTierMilestone(
            code=self.code,
            name=self.name,
            ends_at=self.ends_at,
            country=self.country,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_scheduled_storage_tier_milestone(code: str, name: str) -> ScheduledStorageTierMilestone:
    """Starts a scheduled storage tier milestone in status new."""
    return ScheduledStorageTierMilestone(
        code=code,
        name=name,
        ends_at=0,
        country="",
        feature_name="",
        status=ScheduledStorageTierMilestoneStatus.NEW,
    )


class ScheduledStorageTierMilestoneRule(Protocol):
    """A rule a scheduled storage tier milestone must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledStorageTierMilestone) -> list[str]: ...


@dataclass
class ScheduledStorageTierMilestoneNameLengthRule:
    max_length: int

    def check(self, item: ScheduledStorageTierMilestone) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledStorageTierMilestoneCountryLengthRule:
    max_length: int

    def check(self, item: ScheduledStorageTierMilestone) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledStorageTierMilestoneRequiredCountryRule:
    message: str

    def check(self, item: ScheduledStorageTierMilestone) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledStorageTierMilestoneFeatureNameLengthRule:
    max_length: int

    def check(self, item: ScheduledStorageTierMilestone) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledStorageTierMilestoneEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledStorageTierMilestone) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class ScheduledStorageTierMilestoneCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledStorageTierMilestone) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledStorageTierMilestoneValidator:
    """Runs every rule of a scheduled storage tier milestone."""

    rules: list[ScheduledStorageTierMilestoneRule]

    def validate(self, item: ScheduledStorageTierMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledStorageTierMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledStorageTierMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_storage_tier_milestone_validator() -> ScheduledStorageTierMilestoneValidator:
    return ScheduledStorageTierMilestoneValidator(
        rules=[ScheduledStorageTierMilestoneNameLengthRule(max_length=1000), ScheduledStorageTierMilestoneCountryLengthRule(max_length=16), ScheduledStorageTierMilestoneRequiredCountryRule(message="scheduled storage tier milestone needs a value"), ScheduledStorageTierMilestoneFeatureNameLengthRule(max_length=1000), ScheduledStorageTierMilestoneEndsAtRangeRule(min=16, max=64), ScheduledStorageTierMilestoneCodeLengthRule(max_length=16)],
    )


class ScheduledStorageTierMilestoneStore(Protocol):
    """Keeps scheduled storage tier milestones by code."""

    def find(self, code: str) -> ScheduledStorageTierMilestone | None: ...

    def save(self, item: ScheduledStorageTierMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledStorageTierMilestone]: ...


@dataclass
class MemoryScheduledStorageTierMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledStorageTierMilestone]
    order: list[str]

    def find(self, code: str) -> ScheduledStorageTierMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledStorageTierMilestone) -> None:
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

    def list(self) -> list[ScheduledStorageTierMilestone]:
        out: list[ScheduledStorageTierMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_storage_tier_milestone_store() -> ScheduledStorageTierMilestoneStore:
    return MemoryScheduledStorageTierMilestoneStore(items={}, order=[])


@dataclass
class CachedScheduledStorageTierMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledStorageTierMilestoneStore
    entries: dict[str, ScheduledStorageTierMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledStorageTierMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledStorageTierMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledStorageTierMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledStorageTierMilestone]:
        return self.inner.list()


def new_cached_scheduled_storage_tier_milestone_store(
    inner: MemoryScheduledStorageTierMilestoneStore,
    ttl: int,
    clock: Clock,
) -> ScheduledStorageTierMilestoneStore:
    return CachedScheduledStorageTierMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledStorageTierMilestoneQuery:
    """Selects scheduled storage tier milestones. Empty fields match all."""

    country: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledStorageTierMilestone) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledStorageTierMilestone]) -> list[ScheduledStorageTierMilestone]:
        matched: list[ScheduledStorageTierMilestone] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_storage_tier_milestones(
    store: ScheduledStorageTierMilestoneStore,
    query: ScheduledStorageTierMilestoneQuery,
) -> list[ScheduledStorageTierMilestone]:
    return query.apply(store.list())


class ScheduledStorageTierMilestoneFactor(Protocol):
    """One step of the scheduled storage tier milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledStorageTierMilestone, value: float) -> float: ...


@dataclass
class ScheduledStorageTierMilestoneEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: ScheduledStorageTierMilestone, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class RoundingScheduledStorageTierMilestoneAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledStorageTierMilestone, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumScheduledStorageTierMilestoneAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledStorageTierMilestone, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredScheduledStorageTierMilestoneAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledStorageTierMilestone, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedScheduledStorageTierMilestoneAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledStorageTierMilestone, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledStorageTierMilestoneEngine:
    """Runs the scheduled storage tier milestone steps in order and keeps a trace of each."""

    steps: list[ScheduledStorageTierMilestoneFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ScheduledStorageTierMilestone) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledStorageTierMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_scheduled_storage_tier_milestone_engine(flags: Registry) -> ScheduledStorageTierMilestoneEngine:
    return ScheduledStorageTierMilestoneEngine(
        steps=[ScheduledStorageTierMilestoneEndsAtOffsetAdjuster(weight=0.18), RoundingScheduledStorageTierMilestoneAdjuster(step=0.25), MinimumScheduledStorageTierMilestoneAdjuster(minimum=35.3), TieredScheduledStorageTierMilestoneAdjuster(bounds=[207.0, 5490.0, 7642.0], rates=[1.0, 1.09, 1.06]), FlaggedScheduledStorageTierMilestoneAdjuster(flags=flags, flag="scheduled-storage-tier-milestone-scheduled", percent=0.2)],
        trace=[],
        floor=0.3,
        ceiling=77310.7,
    )


@dataclass
class ScheduledStorageTierMilestoneView:
    """How screens and exports show a scheduled storage tier milestone."""

    code_text: str
    name_text: str
    ends_at: str
    country: str
    feature_name: str
    status_label: str


def to_scheduled_storage_tier_milestone_view(
    item: ScheduledStorageTierMilestone,
) -> ScheduledStorageTierMilestoneView:
    return ScheduledStorageTierMilestoneView(
        code_text=item.code,
        name_text=truncate(item.name, 64),
        ends_at=str(item.ends_at),
        country=truncate(item.country, 80),
        feature_name=item.feature_name,
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_storage_tier_milestone_views(
    items: list[ScheduledStorageTierMilestone],
) -> list[ScheduledStorageTierMilestoneView]:
    views: list[ScheduledStorageTierMilestoneView] = []
    for item in items:
        views.append(to_scheduled_storage_tier_milestone_view(item))
    return views


def sum_scheduled_storage_tier_milestone_view(view: ScheduledStorageTierMilestoneView) -> float:
    parsed_ends_at = int(view.ends_at)
    return float(parsed_ends_at)


@dataclass
class ScheduledStorageTierMilestoneReport:
    """Totals of scheduled storage tier milestones by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_scheduled_storage_tier_milestone_report(
    title: str,
    items: list[ScheduledStorageTierMilestone],
    clock: Clock,
) -> ScheduledStorageTierMilestoneReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledStorageTierMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ScheduledStorageTierMilestoneDesk:
    """Moves scheduled storage tier milestones through their life cycle and keeps a journal of what it did."""

    store: ScheduledStorageTierMilestoneStore
    validator: ScheduledStorageTierMilestoneValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledStorageTierMilestoneEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled storage tier milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledStorageTierMilestoneStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled storage tier milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledStorageTierMilestoneStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled storage tier milestone {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_scheduled_storage_tier_milestone_desk(
    store: ScheduledStorageTierMilestoneStore,
    clock: Clock,
    flags: Registry,
) -> ScheduledStorageTierMilestoneDesk:
    return ScheduledStorageTierMilestoneDesk(
        store=store,
        validator=default_scheduled_storage_tier_milestone_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_storage_tier_milestone_engine(flags),
    )


def scheduled_storage_tier_milestone_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.8
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def scheduled_storage_tier_milestone_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_capped_storage_tier_policies_for_milestone(items: list[CappedStorageTierPolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_scheduled_storage_tier_milestones_from_policy(
    items: list[CappedStorageTierPolicy],
) -> list[ScheduledStorageTierMilestone]:
    out: list[ScheduledStorageTierMilestone] = []
    for item in items:
        derived = new_scheduled_storage_tier_milestone(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def assign_scheduled_storage_tier_milestone(item: ScheduledStorageTierMilestone) -> float:
    return storage_tier_reservation_weight(1, True)
