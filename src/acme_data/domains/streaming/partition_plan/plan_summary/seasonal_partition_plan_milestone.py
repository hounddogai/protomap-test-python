"""Seasonal partition plan milestones: the record, its validation rules, stores, calculation, views, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.consumer_lag.lag_window.default_consumer_lag_draft import (
    classify_default_consumer_lag_draft,
)
from acme_data.domains.streaming.consumer_lag.lag_window.fallback_consumer_lag_window import (
    FallbackConsumerLagWindow,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class SeasonalPartitionPlanMilestoneStatus(StrEnum):
    """Where a seasonal partition plan milestone is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class SeasonalPartitionPlanMilestone:
    """A seasonal partition plan milestone as the partition plan team keeps it."""

    code: str
    title: str
    name: str
    phone: str
    active: bool
    freshness_hours: int
    updated_at: int
    threshold: float
    status: SeasonalPartitionPlanMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalPartitionPlanMilestoneStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: SeasonalPartitionPlanMilestoneStatus) -> bool:
        match self.status:
            case SeasonalPartitionPlanMilestoneStatus.NEW:
                match next_:
                    case SeasonalPartitionPlanMilestoneStatus.FAILED:
                        return True
                return False
            case SeasonalPartitionPlanMilestoneStatus.QUEUED:
                return next_ == SeasonalPartitionPlanMilestoneStatus.RUNNING or next_ == SeasonalPartitionPlanMilestoneStatus.DONE
            case SeasonalPartitionPlanMilestoneStatus.RUNNING:
                return next_ == SeasonalPartitionPlanMilestoneStatus.DONE or next_ == SeasonalPartitionPlanMilestoneStatus.FAILED
            case SeasonalPartitionPlanMilestoneStatus.DONE:
                return next_ == SeasonalPartitionPlanMilestoneStatus.FAILED
        return False

    def move_to(self, next_: SeasonalPartitionPlanMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal partition plan milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def adjusted_total(self) -> float:
        return round(float(self.updated_at) + float(self.freshness_hours), 2)

    def copy(self) -> SeasonalPartitionPlanMilestone:
        return SeasonalPartitionPlanMilestone(
            code=self.code,
            title=self.title,
            name=self.name,
            phone=self.phone,
            active=self.active,
            freshness_hours=self.freshness_hours,
            updated_at=self.updated_at,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_seasonal_partition_plan_milestone(code: str, title: str) -> SeasonalPartitionPlanMilestone:
    """Starts a seasonal partition plan milestone in status new."""
    return SeasonalPartitionPlanMilestone(
        code=code,
        title=title,
        name="",
        phone="",
        active=False,
        freshness_hours=0,
        updated_at=0,
        threshold=0.0,
        status=SeasonalPartitionPlanMilestoneStatus.NEW,
    )


class SeasonalPartitionPlanMilestoneRule(Protocol):
    """A rule a seasonal partition plan milestone must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalPartitionPlanMilestone) -> list[str]: ...


@dataclass
class SeasonalPartitionPlanMilestoneRequiredPhoneRule:
    message: str

    def check(self, item: SeasonalPartitionPlanMilestone) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalPartitionPlanMilestonePhoneLengthRule:
    max_length: int

    def check(self, item: SeasonalPartitionPlanMilestone) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalPartitionPlanMilestoneActiveGuardRule:
    limit: int

    def check(self, item: SeasonalPartitionPlanMilestone) -> list[str]:
        if item.active and item.freshness_hours > self.limit:
            return [f"freshness hours {item.freshness_hours} exceeds {self.limit} while active"]
        return []


@dataclass
class SeasonalPartitionPlanMilestoneCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalPartitionPlanMilestone) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalPartitionPlanMilestoneFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalPartitionPlanMilestone) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalPartitionPlanMilestoneValidator:
    """Runs every rule of a seasonal partition plan milestone."""

    rules: list[SeasonalPartitionPlanMilestoneRule]

    def validate(self, item: SeasonalPartitionPlanMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalPartitionPlanMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalPartitionPlanMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_partition_plan_milestone_validator() -> SeasonalPartitionPlanMilestoneValidator:
    return SeasonalPartitionPlanMilestoneValidator(
        rules=[SeasonalPartitionPlanMilestoneRequiredPhoneRule(message="seasonal partition plan milestone needs a value"), SeasonalPartitionPlanMilestonePhoneLengthRule(max_length=255), SeasonalPartitionPlanMilestoneActiveGuardRule(limit=86400), SeasonalPartitionPlanMilestoneCodePrefixRule(prefix="OPS"), SeasonalPartitionPlanMilestoneFreshnessHoursRangeRule(min=120, max=3600)],
    )


class SeasonalPartitionPlanMilestoneStore(Protocol):
    """Keeps seasonal partition plan milestones by code."""

    def find(self, code: str) -> SeasonalPartitionPlanMilestone | None: ...

    def save(self, item: SeasonalPartitionPlanMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalPartitionPlanMilestone]: ...


@dataclass
class MemorySeasonalPartitionPlanMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalPartitionPlanMilestone]
    order: list[str]

    def find(self, code: str) -> SeasonalPartitionPlanMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalPartitionPlanMilestone) -> None:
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

    def list(self) -> list[SeasonalPartitionPlanMilestone]:
        out: list[SeasonalPartitionPlanMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_partition_plan_milestone_store() -> SeasonalPartitionPlanMilestoneStore:
    return MemorySeasonalPartitionPlanMilestoneStore(items={}, order=[])


@dataclass
class CachedSeasonalPartitionPlanMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalPartitionPlanMilestoneStore
    entries: dict[str, SeasonalPartitionPlanMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalPartitionPlanMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalPartitionPlanMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalPartitionPlanMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalPartitionPlanMilestone]:
        return self.inner.list()


def new_cached_seasonal_partition_plan_milestone_store(
    inner: MemorySeasonalPartitionPlanMilestoneStore,
    ttl: int,
    clock: Clock,
) -> SeasonalPartitionPlanMilestoneStore:
    return CachedSeasonalPartitionPlanMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalPartitionPlanMilestoneQuery:
    """Selects seasonal partition plan milestones. Empty fields match all."""

    title: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalPartitionPlanMilestone) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalPartitionPlanMilestone]) -> list[SeasonalPartitionPlanMilestone]:
        matched: list[SeasonalPartitionPlanMilestone] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_partition_plan_milestones(
    store: SeasonalPartitionPlanMilestoneStore,
    query: SeasonalPartitionPlanMilestoneQuery,
) -> list[SeasonalPartitionPlanMilestone]:
    return query.apply(store.list())


class SeasonalPartitionPlanMilestoneStep(Protocol):
    """One step of the seasonal partition plan milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalPartitionPlanMilestone, value: float) -> float: ...


@dataclass
class MinimumSeasonalPartitionPlanMilestoneAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalPartitionPlanMilestone, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingSeasonalPartitionPlanMilestoneAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalPartitionPlanMilestone, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TitleSeasonalPartitionPlanMilestoneAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: SeasonalPartitionPlanMilestone, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapSeasonalPartitionPlanMilestoneAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalPartitionPlanMilestone, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SeasonalPartitionPlanMilestoneEngine:
    """Runs the seasonal partition plan milestone steps in order and keeps a trace of each."""

    steps: list[SeasonalPartitionPlanMilestoneStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SeasonalPartitionPlanMilestone) -> float:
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

    def evaluate_all(self, items: list[SeasonalPartitionPlanMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_seasonal_partition_plan_milestone_engine() -> SeasonalPartitionPlanMilestoneEngine:
    return SeasonalPartitionPlanMilestoneEngine(
        steps=[MinimumSeasonalPartitionPlanMilestoneAdjuster(minimum=30.4), RoundingSeasonalPartitionPlanMilestoneAdjuster(step=0.05), TitleSeasonalPartitionPlanMilestoneAdjuster(factors={"central": 1.13}), CapSeasonalPartitionPlanMilestoneAdjuster(cap=15750.0)],
        trace=[],
        floor=4.2,
        ceiling=68339.2,
    )


@dataclass
class SeasonalPartitionPlanMilestoneView:
    """How screens and exports show a seasonal partition plan milestone."""

    code: str
    title_text: str
    name: str
    phone: str
    active: str
    freshness_hours: str
    updated_at_text: str
    threshold: str
    status_label: str


def to_seasonal_partition_plan_milestone_view(
    item: SeasonalPartitionPlanMilestone,
) -> SeasonalPartitionPlanMilestoneView:
    return SeasonalPartitionPlanMilestoneView(
        code=item.code,
        title_text=truncate(item.title, 40),
        name=item.name,
        phone=item.phone,
        active=f"{item.active}",
        freshness_hours=str(item.freshness_hours),
        updated_at_text=str(item.updated_at),
        threshold=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_partition_plan_milestone_views(
    items: list[SeasonalPartitionPlanMilestone],
) -> list[SeasonalPartitionPlanMilestoneView]:
    views: list[SeasonalPartitionPlanMilestoneView] = []
    for item in items:
        views.append(to_seasonal_partition_plan_milestone_view(item))
    return views


def sum_seasonal_partition_plan_milestone_view(view: SeasonalPartitionPlanMilestoneView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_updated_at = int(view.updated_at_text)
    parsed_threshold = float(view.threshold)
    return float(parsed_freshness_hours) + float(parsed_updated_at) + parsed_threshold


@dataclass
class SeasonalPartitionPlanMilestoneCoordinator:
    """Moves seasonal partition plan milestones through their life cycle and keeps a journal of what it did."""

    store: SeasonalPartitionPlanMilestoneStore
    validator: SeasonalPartitionPlanMilestoneValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalPartitionPlanMilestoneEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal partition plan milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalPartitionPlanMilestoneStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal partition plan milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalPartitionPlanMilestoneStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal partition plan milestone {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_seasonal_partition_plan_milestone_coordinator(
    store: SeasonalPartitionPlanMilestoneStore,
    clock: Clock,
) -> SeasonalPartitionPlanMilestoneCoordinator:
    return SeasonalPartitionPlanMilestoneCoordinator(
        store=store,
        validator=default_seasonal_partition_plan_milestone_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_partition_plan_milestone_engine(),
    )


def merge_seasonal_partition_plan_milestone_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_seasonal_partition_plan_milestone(score: float) -> str:
    """Names the band a seasonal partition plan milestone score falls in."""
    if score < 5.1:
        return "ok"
    if score < 14.8:
        return "low"
    if score < 97.5:
        return "high"
    return "critical"


def summarize_fallback_consumer_lag_windows_for_milestone(
    items: list[FallbackConsumerLagWindow],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_seasonal_partition_plan_milestones_from_window(
    items: list[FallbackConsumerLagWindow],
) -> list[SeasonalPartitionPlanMilestone]:
    out: list[SeasonalPartitionPlanMilestone] = []
    for item in items:
        derived = new_seasonal_partition_plan_milestone(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def reconcile_seasonal_partition_plan_milestone(item: SeasonalPartitionPlanMilestone) -> str:
    return classify_default_consumer_lag_draft(item.adjusted_total())
