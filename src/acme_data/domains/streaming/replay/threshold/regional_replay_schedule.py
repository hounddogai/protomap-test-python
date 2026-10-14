"""Regional replay schedules: the record, its validation rules, stores, calculation, views, reports, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.topic.record_item.lenient_topic_record import classify_lenient_topic_record
from acme_data.domains.streaming.topic.record_item.topic_milestone import TopicMilestone
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RegionalReplayScheduleStatus(StrEnum):
    """Where a regional replay schedule is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RegionalReplaySchedule:
    """A regional replay schedule. Its code is unique within a tenant."""

    code: str
    label: str
    dataset_id: str
    cost: float
    limit: int
    budget: float
    ends_at: int
    status: RegionalReplayScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalReplayScheduleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RegionalReplayScheduleStatus) -> bool:
        match self.status:
            case RegionalReplayScheduleStatus.NEW:
                return next_ == RegionalReplayScheduleStatus.RUNNING
            case RegionalReplayScheduleStatus.QUEUED:
                match next_:
                    case RegionalReplayScheduleStatus.RUNNING | RegionalReplayScheduleStatus.DONE:
                        return True
                return False
            case RegionalReplayScheduleStatus.RUNNING:
                return next_ == RegionalReplayScheduleStatus.DONE
            case RegionalReplayScheduleStatus.DONE:
                return next_ == RegionalReplayScheduleStatus.FAILED
        return False

    def move_to(self, next_: RegionalReplayScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional replay schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{'regional replay schedule'} {self.code}"

    def net_total(self) -> float:
        return round(float(self.limit) - float(self.ends_at), 2)

    def copy(self) -> RegionalReplaySchedule:
        return RegionalReplaySchedule(
            code=self.code,
            label=self.label,
            dataset_id=self.dataset_id,
            cost=self.cost,
            limit=self.limit,
            budget=self.budget,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_regional_replay_schedule(code: str, label: str) -> RegionalReplaySchedule:
    """Starts a regional replay schedule in status new."""
    return RegionalReplaySchedule(
        code=code,
        label=label,
        dataset_id="",
        cost=0.0,
        limit=0,
        budget=0.0,
        ends_at=0,
        status=RegionalReplayScheduleStatus.NEW,
    )


class RegionalReplayScheduleRule(Protocol):
    """A rule a regional replay schedule must pass. Check returns its problems, or none."""

    def check(self, item: RegionalReplaySchedule) -> list[str]: ...


@dataclass
class RegionalReplayScheduleRequiredDatasetIdRule:
    message: str

    def check(self, item: RegionalReplaySchedule) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalReplayScheduleEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: RegionalReplaySchedule) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class RegionalReplayScheduleDatasetIdLengthRule:
    max_length: int

    def check(self, item: RegionalReplaySchedule) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalReplayScheduleCodeLengthRule:
    max_length: int

    def check(self, item: RegionalReplaySchedule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalReplayScheduleValidator:
    """Runs every rule of a regional replay schedule."""

    rules: list[RegionalReplayScheduleRule]

    def validate(self, item: RegionalReplaySchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalReplaySchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalReplaySchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_replay_schedule_validator() -> RegionalReplayScheduleValidator:
    return RegionalReplayScheduleValidator(
        rules=[RegionalReplayScheduleRequiredDatasetIdRule(message="regional replay schedule needs an entry"), RegionalReplayScheduleEndsAtRangeRule(min=32, max=120), RegionalReplayScheduleDatasetIdLengthRule(max_length=32), RegionalReplayScheduleCodeLengthRule(max_length=120)],
    )


class RegionalReplayScheduleStore(Protocol):
    """Keeps regional replay schedules by code."""

    def find(self, code: str) -> RegionalReplaySchedule | None: ...

    def save(self, item: RegionalReplaySchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalReplaySchedule]: ...


@dataclass
class MemoryRegionalReplayScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalReplaySchedule]
    order: list[str]

    def find(self, code: str) -> RegionalReplaySchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalReplaySchedule) -> None:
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

    def list(self) -> list[RegionalReplaySchedule]:
        out: list[RegionalReplaySchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_replay_schedule_store() -> RegionalReplayScheduleStore:
    return MemoryRegionalReplayScheduleStore(items={}, order=[])


@dataclass
class CachedRegionalReplayScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalReplayScheduleStore
    entries: dict[str, RegionalReplaySchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalReplaySchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalReplaySchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalReplaySchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalReplaySchedule]:
        return self.inner.list()


def new_cached_regional_replay_schedule_store(
    inner: MemoryRegionalReplayScheduleStore,
    ttl: int,
    clock: Clock,
) -> RegionalReplayScheduleStore:
    return CachedRegionalReplayScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalReplayScheduleQuery:
    """Selects regional replay schedules. Empty fields match all."""

    label: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalReplaySchedule) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalReplaySchedule]) -> list[RegionalReplaySchedule]:
        matched: list[RegionalReplaySchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_replay_schedules(
    store: RegionalReplayScheduleStore,
    query: RegionalReplayScheduleQuery,
) -> list[RegionalReplaySchedule]:
    return query.apply(store.list())


class RegionalReplayScheduleStep(Protocol):
    """One step of the regional replay schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalReplaySchedule, value: float) -> float: ...


@dataclass
class PercentRegionalReplayScheduleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalReplaySchedule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredRegionalReplayScheduleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalReplaySchedule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RegionalReplayScheduleEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: RegionalReplaySchedule, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class MinimumRegionalReplayScheduleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalReplaySchedule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RegionalReplayScheduleEngine:
    """Runs the regional replay schedule steps in order and keeps a trace of each."""

    steps: list[RegionalReplayScheduleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RegionalReplaySchedule) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalReplaySchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_regional_replay_schedule_engine() -> RegionalReplayScheduleEngine:
    return RegionalReplayScheduleEngine(
        steps=[PercentRegionalReplayScheduleAdjuster(percent=-3.4), TieredRegionalReplayScheduleAdjuster(bounds=[2892.0, 2911.0, 6155.0, 9414.0], rates=[1.03, 0.98, 1.18, 0.87]), RegionalReplayScheduleEndsAtOffsetAdjuster(weight=0.45), MinimumRegionalReplayScheduleAdjuster(minimum=18.3)],
        trace=[],
        floor=4.5,
        ceiling=33270.5,
    )


@dataclass
class RegionalReplayScheduleView:
    """How screens and exports show a regional replay schedule."""

    code_text: str
    label: str
    dataset_id_text: str
    cost: str
    limit_text: str
    budget: str
    ends_at: str
    status_label: str


def to_regional_replay_schedule_view(item: RegionalReplaySchedule) -> RegionalReplayScheduleView:
    return RegionalReplayScheduleView(
        code_text=item.code,
        label=item.label,
        dataset_id_text=item.dataset_id,
        cost=format(item.cost, ".2f"),
        limit_text=str(item.limit),
        budget=format(item.budget, ".2f"),
        ends_at=str(item.ends_at),
        status_label=f"{item.status}".upper(),
    )


def to_regional_replay_schedule_views(items: list[RegionalReplaySchedule]) -> list[RegionalReplayScheduleView]:
    views: list[RegionalReplayScheduleView] = []
    for item in items:
        views.append(to_regional_replay_schedule_view(item))
    return views


def sum_regional_replay_schedule_view(view: RegionalReplayScheduleView) -> float:
    parsed_cost = float(view.cost)
    parsed_limit = int(view.limit_text)
    parsed_budget = float(view.budget)
    return parsed_cost + float(parsed_limit) + parsed_budget


@dataclass
class RegionalReplayScheduleReport:
    """Totals of regional replay schedules by label."""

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


def build_regional_replay_schedule_report(
    title: str,
    items: list[RegionalReplaySchedule],
    clock: Clock,
) -> RegionalReplayScheduleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return RegionalReplayScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def regional_replay_schedule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def merge_regional_replay_schedule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_regional_replay_schedule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-replay-schedule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_topic_milestones_for_schedule(items: list[TopicMilestone]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_regional_replay_schedules_from_milestone(items: list[TopicMilestone]) -> list[RegionalReplaySchedule]:
    out: list[RegionalReplaySchedule] = []
    for item in items:
        derived = new_regional_replay_schedule(item.code + "-plan", item.label())
        out.append(derived)
    return out


def rank_regional_replay_schedule(item: RegionalReplaySchedule) -> str:
    return classify_lenient_topic_record(item.net_total())
