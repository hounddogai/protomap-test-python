"""Partition plan schedules: the record, its validation rules, stores, calculation, views, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.partition_plan.adjustment.lenient_partition_plan_summary import (
    LenientPartitionPlanSummary,
)
from acme_data.domains.streaming.partition_plan.adjustment.partition_plan_summary import (
    partition_plan_summary_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class PartitionPlanScheduleStatus(StrEnum):
    """Where a partition plan schedule is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PartitionPlanSchedule:
    """A partition plan schedule as the partition plan team keeps it."""

    code: str
    label: str
    name: str
    drift: float
    freshness_hours: int
    archived: bool
    status: PartitionPlanScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PartitionPlanScheduleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PartitionPlanScheduleStatus) -> bool:
        match self.status:
            case PartitionPlanScheduleStatus.NEW:
                return next_ == PartitionPlanScheduleStatus.RUNNING or next_ == PartitionPlanScheduleStatus.FAILED
            case PartitionPlanScheduleStatus.QUEUED:
                match next_:
                    case PartitionPlanScheduleStatus.RUNNING | PartitionPlanScheduleStatus.FAILED:
                        return True
                return False
            case PartitionPlanScheduleStatus.RUNNING:
                match next_:
                    case PartitionPlanScheduleStatus.DONE | PartitionPlanScheduleStatus.FAILED:
                        return True
                return False
            case PartitionPlanScheduleStatus.DONE:
                return next_ == PartitionPlanScheduleStatus.FAILED
        return False

    def move_to(self, next_: PartitionPlanScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"partition plan schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_value(self) -> float:
        return round(self.drift * float(self.freshness_hours), 2)

    def copy(self) -> PartitionPlanSchedule:
        return PartitionPlanSchedule(
            code=self.code,
            label=self.label,
            name=self.name,
            drift=self.drift,
            freshness_hours=self.freshness_hours,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_partition_plan_schedule(code: str, label: str) -> PartitionPlanSchedule:
    """Starts a partition plan schedule in status new."""
    return PartitionPlanSchedule(
        code=code,
        label=label,
        name="",
        drift=0.0,
        freshness_hours=0,
        archived=False,
        status=PartitionPlanScheduleStatus.NEW,
    )


class PartitionPlanScheduleRule(Protocol):
    """A rule a partition plan schedule must pass. Check returns its problems, or none."""

    def check(self, item: PartitionPlanSchedule) -> list[str]: ...


@dataclass
class PartitionPlanScheduleDriftRangeRule:
    min: float
    max: float

    def check(self, item: PartitionPlanSchedule) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PartitionPlanScheduleFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: PartitionPlanSchedule) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PartitionPlanScheduleArchivedGuardRule:
    limit: float

    def check(self, item: PartitionPlanSchedule) -> list[str]:
        if item.archived and item.drift > self.limit:
            return [f"drift {item.drift} exceeds {self.limit} while archived"]
        return []


@dataclass
class PartitionPlanScheduleAllowedCodeRule:
    allowed: list[str]

    def check(self, item: PartitionPlanSchedule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class PartitionPlanScheduleValidator:
    """Runs every rule of a partition plan schedule."""

    rules: list[PartitionPlanScheduleRule]

    def validate(self, item: PartitionPlanSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PartitionPlanSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PartitionPlanSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_partition_plan_schedule_validator() -> PartitionPlanScheduleValidator:
    return PartitionPlanScheduleValidator(
        rules=[PartitionPlanScheduleDriftRangeRule(min=6.0, max=2350.0), PartitionPlanScheduleFreshnessHoursRangeRule(min=1000, max=1000), PartitionPlanScheduleArchivedGuardRule(limit=0.4), PartitionPlanScheduleAllowedCodeRule(allowed=[])],
    )


class PartitionPlanScheduleStore(Protocol):
    """Keeps partition plan schedules by code."""

    def find(self, code: str) -> PartitionPlanSchedule | None: ...

    def save(self, item: PartitionPlanSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PartitionPlanSchedule]: ...


@dataclass
class MemoryPartitionPlanScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PartitionPlanSchedule]
    order: list[str]

    def find(self, code: str) -> PartitionPlanSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PartitionPlanSchedule) -> None:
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

    def list(self) -> list[PartitionPlanSchedule]:
        out: list[PartitionPlanSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_partition_plan_schedule_store() -> PartitionPlanScheduleStore:
    return MemoryPartitionPlanScheduleStore(items={}, order=[])


@dataclass
class CachedPartitionPlanScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPartitionPlanScheduleStore
    entries: dict[str, PartitionPlanSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PartitionPlanSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PartitionPlanSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PartitionPlanSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PartitionPlanSchedule]:
        return self.inner.list()


def new_cached_partition_plan_schedule_store(
    inner: MemoryPartitionPlanScheduleStore,
    ttl: int,
    clock: Clock,
) -> PartitionPlanScheduleStore:
    return CachedPartitionPlanScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PartitionPlanScheduleQuery:
    """Selects partition plan schedules. Empty fields match all."""

    label: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: PartitionPlanSchedule) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PartitionPlanSchedule]) -> list[PartitionPlanSchedule]:
        matched: list[PartitionPlanSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_partition_plan_schedules(
    store: PartitionPlanScheduleStore,
    query: PartitionPlanScheduleQuery,
) -> list[PartitionPlanSchedule]:
    return query.apply(store.list())


class PartitionPlanScheduleStep(Protocol):
    """One step of the partition plan schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PartitionPlanSchedule, value: float) -> float: ...


@dataclass
class MinimumPartitionPlanScheduleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PartitionPlanSchedule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PartitionPlanScheduleFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: PartitionPlanSchedule, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class CapPartitionPlanScheduleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PartitionPlanSchedule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingPartitionPlanScheduleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PartitionPlanSchedule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentPartitionPlanScheduleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PartitionPlanSchedule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedPartitionPlanScheduleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PartitionPlanSchedule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PartitionPlanScheduleEngine:
    """Runs the partition plan schedule steps in order and keeps a trace of each."""

    steps: list[PartitionPlanScheduleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PartitionPlanSchedule) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PartitionPlanSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_partition_plan_schedule_engine(flags: Registry) -> PartitionPlanScheduleEngine:
    return PartitionPlanScheduleEngine(
        steps=[MinimumPartitionPlanScheduleAdjuster(minimum=31.8), PartitionPlanScheduleFreshnessHoursOffsetAdjuster(weight=0.41), CapPartitionPlanScheduleAdjuster(cap=8129.0), RoundingPartitionPlanScheduleAdjuster(step=5.0), PercentPartitionPlanScheduleAdjuster(percent=20.6), FlaggedPartitionPlanScheduleAdjuster(flags=flags, flag="partition-plan-schedule-seasonal", percent=-6.4)],
        trace=[],
        floor=0.4,
        ceiling=96021.4,
    )


@dataclass
class PartitionPlanScheduleView:
    """How screens and exports show a partition plan schedule."""

    code: str
    label: str
    name: str
    drift: str
    freshness_hours_text: str
    archived: str
    status_label: str


def to_partition_plan_schedule_view(item: PartitionPlanSchedule) -> PartitionPlanScheduleView:
    return PartitionPlanScheduleView(
        code=item.code,
        label=item.label,
        name=truncate(item.name, 40),
        drift=format(item.drift, ".2f"),
        freshness_hours_text=str(item.freshness_hours),
        archived=f"{item.archived}",
        status_label=f"{item.status}".upper(),
    )


def to_partition_plan_schedule_views(items: list[PartitionPlanSchedule]) -> list[PartitionPlanScheduleView]:
    views: list[PartitionPlanScheduleView] = []
    for item in items:
        views.append(to_partition_plan_schedule_view(item))
    return views


def sum_partition_plan_schedule_view(view: PartitionPlanScheduleView) -> float:
    parsed_drift = float(view.drift)
    parsed_freshness_hours = int(view.freshness_hours_text)
    return parsed_drift + float(parsed_freshness_hours)


@dataclass
class PartitionPlanScheduleCoordinator:
    """Moves partition plan schedules through their life cycle and keeps a journal of what it did."""

    store: PartitionPlanScheduleStore
    validator: PartitionPlanScheduleValidator
    clock: Clock
    journal: list[str]
    engine: PartitionPlanScheduleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(PartitionPlanScheduleStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PartitionPlanScheduleStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan schedule {code} not found")
        result = self.engine.run(item)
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


def new_partition_plan_schedule_coordinator(
    store: PartitionPlanScheduleStore,
    clock: Clock,
    flags: Registry,
) -> PartitionPlanScheduleCoordinator:
    return PartitionPlanScheduleCoordinator(
        store=store,
        validator=default_partition_plan_schedule_validator(),
        clock=clock,
        journal=[],
        engine=default_partition_plan_schedule_engine(flags),
    )


def partition_plan_schedule_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_partition_plan_schedule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("partition-plan-schedule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_lenient_partition_plan_summaries_for_schedule(
    items: list[LenientPartitionPlanSummary],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_partition_plan_schedules_from_summary(
    items: list[LenientPartitionPlanSummary],
) -> list[PartitionPlanSchedule]:
    out: list[PartitionPlanSchedule] = []
    for item in items:
        derived = new_partition_plan_schedule(item.code + "-copy", item.label())
        out.append(derived)
    return out


def derive_partition_plan_schedule(item: PartitionPlanSchedule) -> float:
    return partition_plan_summary_weight(8, True)
