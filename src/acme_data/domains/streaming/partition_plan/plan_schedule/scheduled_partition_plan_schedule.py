"""Scheduled partition plan schedules: the record, its validation rules, stores, calculation, views, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.consumer_lag.lag_threshold.capped_consumer_lag_threshold import (
    CappedConsumerLagThreshold,
    capped_consumer_lag_threshold_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class ScheduledPartitionPlanScheduleStatus(StrEnum):
    """Where a scheduled partition plan schedule is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ScheduledPartitionPlanSchedule:
    """A scheduled partition plan schedule. Its code is unique within a tenant."""

    code: str
    label: str
    column: str
    description: str
    channel: str
    feature_name: str
    external_ref: str
    window_days: int
    floor_value: float
    locale: str
    status: ScheduledPartitionPlanScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledPartitionPlanScheduleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledPartitionPlanScheduleStatus) -> bool:
        match self.status:
            case ScheduledPartitionPlanScheduleStatus.CREATED:
                match next_:
                    case ScheduledPartitionPlanScheduleStatus.RETIRED:
                        return True
                return False
            case ScheduledPartitionPlanScheduleStatus.VALIDATED:
                match next_:
                    case ScheduledPartitionPlanScheduleStatus.PUBLISHED:
                        return True
                return False
            case ScheduledPartitionPlanScheduleStatus.PUBLISHED:
                match next_:
                    case ScheduledPartitionPlanScheduleStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledPartitionPlanScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled partition plan schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_volume(self) -> float:
        return round(self.floor_value - float(self.window_days), 2)

    def copy(self) -> ScheduledPartitionPlanSchedule:
        return ScheduledPartitionPlanSchedule(
            code=self.code,
            label=self.label,
            column=self.column,
            description=self.description,
            channel=self.channel,
            feature_name=self.feature_name,
            external_ref=self.external_ref,
            window_days=self.window_days,
            floor_value=self.floor_value,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_scheduled_partition_plan_schedule(code: str, label: str) -> ScheduledPartitionPlanSchedule:
    """Starts a scheduled partition plan schedule in status created."""
    return ScheduledPartitionPlanSchedule(
        code=code,
        label=label,
        column="",
        description="",
        channel="",
        feature_name="",
        external_ref="",
        window_days=0,
        floor_value=0.0,
        locale="",
        status=ScheduledPartitionPlanScheduleStatus.CREATED,
    )


class ScheduledPartitionPlanScheduleRule(Protocol):
    """A rule a scheduled partition plan schedule must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledPartitionPlanSchedule) -> list[str]: ...


@dataclass
class ScheduledPartitionPlanScheduleLabelLengthRule:
    max_length: int

    def check(self, item: ScheduledPartitionPlanSchedule) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledPartitionPlanScheduleCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledPartitionPlanSchedule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledPartitionPlanScheduleRequiredColumnRule:
    message: str

    def check(self, item: ScheduledPartitionPlanSchedule) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledPartitionPlanScheduleCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledPartitionPlanSchedule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledPartitionPlanScheduleRequiredDescriptionRule:
    message: str

    def check(self, item: ScheduledPartitionPlanSchedule) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledPartitionPlanScheduleWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledPartitionPlanSchedule) -> list[str]:
        value = item.window_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"window days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"window days {value} is above {self.max}")
        return problems


@dataclass
class ScheduledPartitionPlanScheduleValidator:
    """Runs every rule of a scheduled partition plan schedule."""

    rules: list[ScheduledPartitionPlanScheduleRule]

    def validate(self, item: ScheduledPartitionPlanSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledPartitionPlanSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledPartitionPlanSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_partition_plan_schedule_validator() -> ScheduledPartitionPlanScheduleValidator:
    return ScheduledPartitionPlanScheduleValidator(
        rules=[ScheduledPartitionPlanScheduleLabelLengthRule(max_length=255), ScheduledPartitionPlanScheduleCodePrefixRule(prefix="OPS"), ScheduledPartitionPlanScheduleRequiredColumnRule(message="scheduled partition plan schedule needs this field"), ScheduledPartitionPlanScheduleCodeLengthRule(max_length=3600), ScheduledPartitionPlanScheduleRequiredDescriptionRule(message="scheduled partition plan schedule needs a value"), ScheduledPartitionPlanScheduleWindowDaysRangeRule(min=32, max=64)],
    )


class ScheduledPartitionPlanScheduleStore(Protocol):
    """Keeps scheduled partition plan schedules by code."""

    def find(self, code: str) -> ScheduledPartitionPlanSchedule | None: ...

    def save(self, item: ScheduledPartitionPlanSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledPartitionPlanSchedule]: ...


@dataclass
class MemoryScheduledPartitionPlanScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledPartitionPlanSchedule]
    order: list[str]

    def find(self, code: str) -> ScheduledPartitionPlanSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledPartitionPlanSchedule) -> None:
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

    def list(self) -> list[ScheduledPartitionPlanSchedule]:
        out: list[ScheduledPartitionPlanSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_partition_plan_schedule_store() -> ScheduledPartitionPlanScheduleStore:
    return MemoryScheduledPartitionPlanScheduleStore(items={}, order=[])


@dataclass
class CachedScheduledPartitionPlanScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledPartitionPlanScheduleStore
    entries: dict[str, ScheduledPartitionPlanSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledPartitionPlanSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledPartitionPlanSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledPartitionPlanSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledPartitionPlanSchedule]:
        return self.inner.list()


def new_cached_scheduled_partition_plan_schedule_store(
    inner: MemoryScheduledPartitionPlanScheduleStore,
    ttl: int,
    clock: Clock,
) -> ScheduledPartitionPlanScheduleStore:
    return CachedScheduledPartitionPlanScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledPartitionPlanScheduleQuery:
    """Selects scheduled partition plan schedules. Empty fields match all."""

    channel: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledPartitionPlanSchedule) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledPartitionPlanSchedule]) -> list[ScheduledPartitionPlanSchedule]:
        matched: list[ScheduledPartitionPlanSchedule] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_partition_plan_schedules(
    store: ScheduledPartitionPlanScheduleStore,
    query: ScheduledPartitionPlanScheduleQuery,
) -> list[ScheduledPartitionPlanSchedule]:
    return query.apply(store.list())


class ScheduledPartitionPlanScheduleModifier(Protocol):
    """One step of the scheduled partition plan schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledPartitionPlanSchedule, value: float) -> float: ...


@dataclass
class PercentScheduledPartitionPlanScheduleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledPartitionPlanSchedule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledPartitionPlanScheduleWindowDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus window days times {self.weight}"

    def adjust(self, item: ScheduledPartitionPlanSchedule, value: float) -> float:
        return value + float(item.window_days) * self.weight


@dataclass
class TieredScheduledPartitionPlanScheduleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledPartitionPlanSchedule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapScheduledPartitionPlanScheduleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledPartitionPlanSchedule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ChannelScheduledPartitionPlanScheduleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: ScheduledPartitionPlanSchedule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ScheduledPartitionPlanScheduleEngine:
    """Runs the scheduled partition plan schedule steps in order and keeps a trace of each."""

    steps: list[ScheduledPartitionPlanScheduleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ScheduledPartitionPlanSchedule) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[ScheduledPartitionPlanSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_scheduled_partition_plan_schedule_engine() -> ScheduledPartitionPlanScheduleEngine:
    return ScheduledPartitionPlanScheduleEngine(
        steps=[PercentScheduledPartitionPlanScheduleAdjuster(percent=-10.6), ScheduledPartitionPlanScheduleWindowDaysOffsetAdjuster(weight=0.55), TieredScheduledPartitionPlanScheduleAdjuster(bounds=[3551.0, 5589.0, 5995.0], rates=[0.86, 0.9, 0.81]), CapScheduledPartitionPlanScheduleAdjuster(cap=5735.0), ChannelScheduledPartitionPlanScheduleAdjuster(factors={"central": 1.34})],
        trace=[],
        floor=3.1,
        ceiling=74429.7,
    )


@dataclass
class ScheduledPartitionPlanScheduleView:
    """How screens and exports show a scheduled partition plan schedule."""

    code: str
    label: str
    column: str
    description: str
    channel: str
    feature_name_text: str
    external_ref_text: str
    window_days_text: str
    floor_value: str
    locale: str
    status_label: str


def to_scheduled_partition_plan_schedule_view(
    item: ScheduledPartitionPlanSchedule,
) -> ScheduledPartitionPlanScheduleView:
    return ScheduledPartitionPlanScheduleView(
        code=item.code,
        label=truncate(item.label, 64),
        column=item.column,
        description=item.description,
        channel=item.channel,
        feature_name_text=truncate(item.feature_name, 120),
        external_ref_text=truncate(item.external_ref, 120),
        window_days_text=str(item.window_days),
        floor_value=format(item.floor_value, ".2f"),
        locale=item.locale,
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_partition_plan_schedule_views(
    items: list[ScheduledPartitionPlanSchedule],
) -> list[ScheduledPartitionPlanScheduleView]:
    views: list[ScheduledPartitionPlanScheduleView] = []
    for item in items:
        views.append(to_scheduled_partition_plan_schedule_view(item))
    return views


def sum_scheduled_partition_plan_schedule_view(view: ScheduledPartitionPlanScheduleView) -> float:
    parsed_window_days = int(view.window_days_text)
    parsed_floor_value = float(view.floor_value)
    return float(parsed_window_days) + parsed_floor_value


@dataclass
class ScheduledPartitionPlanScheduleWorkflow:
    """Moves scheduled partition plan schedules through their life cycle and keeps a journal of what it did."""

    store: ScheduledPartitionPlanScheduleStore
    validator: ScheduledPartitionPlanScheduleValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledPartitionPlanScheduleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled partition plan schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledPartitionPlanScheduleStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled partition plan schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledPartitionPlanScheduleStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled partition plan schedule {code} not found")
        result = self.engine.evaluate(item)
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


def new_scheduled_partition_plan_schedule_workflow(
    store: ScheduledPartitionPlanScheduleStore,
    clock: Clock,
) -> ScheduledPartitionPlanScheduleWorkflow:
    return ScheduledPartitionPlanScheduleWorkflow(
        store=store,
        validator=default_scheduled_partition_plan_schedule_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_partition_plan_schedule_engine(),
    )


def classify_scheduled_partition_plan_schedule(score: float) -> str:
    """Names the band a scheduled partition plan schedule score falls in."""
    if score < 21.5:
        return "ok"
    if score < 43.2:
        return "minimal"
    return "medium"


def scheduled_partition_plan_schedule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.15
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def scheduled_partition_plan_schedule_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def normalize_scheduled_partition_plan_schedule_code(code: str) -> str:
    """Puts a scheduled partition plan schedule code in its canonical SPPS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SPPS-"):
        return clean
    return f"SPPS-{clean.replace(' ', '-')}"


def summarize_capped_consumer_lag_thresholds_for_schedule(
    items: list[CappedConsumerLagThreshold],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_scheduled_partition_plan_schedules_from_threshold(
    items: list[CappedConsumerLagThreshold],
) -> list[ScheduledPartitionPlanSchedule]:
    out: list[ScheduledPartitionPlanSchedule] = []
    for item in items:
        derived = new_scheduled_partition_plan_schedule(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def merge_scheduled_partition_plan_schedule(item: ScheduledPartitionPlanSchedule) -> float:
    return capped_consumer_lag_threshold_weight(8, True)
