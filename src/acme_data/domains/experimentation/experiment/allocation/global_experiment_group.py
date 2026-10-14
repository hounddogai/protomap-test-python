"""Global experiment groups: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlobalExperimentGroupStatus(StrEnum):
    """Where a global experiment group is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class GlobalExperimentGroup:
    """The record of a global experiment group and its current status."""

    code: str
    label: str
    channel: str
    updated_at: int
    rate: float
    accuracy: float
    cost: float
    feature_name: str
    status: GlobalExperimentGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalExperimentGroupStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: GlobalExperimentGroupStatus) -> bool:
        match self.status:
            case GlobalExperimentGroupStatus.NEW:
                match next_:
                    case GlobalExperimentGroupStatus.QUEUED:
                        return True
                return False
            case GlobalExperimentGroupStatus.QUEUED:
                return next_ == GlobalExperimentGroupStatus.RUNNING or next_ == GlobalExperimentGroupStatus.FAILED
            case GlobalExperimentGroupStatus.RUNNING:
                return next_ == GlobalExperimentGroupStatus.DONE or next_ == GlobalExperimentGroupStatus.FAILED
            case GlobalExperimentGroupStatus.DONE:
                match next_:
                    case GlobalExperimentGroupStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalExperimentGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global experiment group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_exposure(self) -> float:
        return round(self.cost * float(self.updated_at), 2)

    def copy(self) -> GlobalExperimentGroup:
        return GlobalExperimentGroup(
            code=self.code,
            label=self.label,
            channel=self.channel,
            updated_at=self.updated_at,
            rate=self.rate,
            accuracy=self.accuracy,
            cost=self.cost,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_global_experiment_group(code: str, label: str) -> GlobalExperimentGroup:
    """Starts a global experiment group in status new."""
    return GlobalExperimentGroup(
        code=code,
        label=label,
        channel="",
        updated_at=0,
        rate=0.0,
        accuracy=0.0,
        cost=0.0,
        feature_name="",
        status=GlobalExperimentGroupStatus.NEW,
    )


class GlobalExperimentGroupRule(Protocol):
    """A rule a global experiment group must pass. Check returns its problems, or none."""

    def check(self, item: GlobalExperimentGroup) -> list[str]: ...


@dataclass
class GlobalExperimentGroupRateRangeRule:
    min: float
    max: float

    def check(self, item: GlobalExperimentGroup) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalExperimentGroupCodePrefixRule:
    prefix: str

    def check(self, item: GlobalExperimentGroup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalExperimentGroupFeatureNameLengthRule:
    max_length: int

    def check(self, item: GlobalExperimentGroup) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalExperimentGroupValidator:
    """Runs every rule of a global experiment group."""

    rules: list[GlobalExperimentGroupRule]

    def validate(self, item: GlobalExperimentGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalExperimentGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalExperimentGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_experiment_group_validator() -> GlobalExperimentGroupValidator:
    return GlobalExperimentGroupValidator(
        rules=[GlobalExperimentGroupRateRangeRule(min=9.4, max=1396.1), GlobalExperimentGroupCodePrefixRule(prefix="Q"), GlobalExperimentGroupFeatureNameLengthRule(max_length=120)],
    )


class GlobalExperimentGroupStore(Protocol):
    """Keeps global experiment groups by code."""

    def find(self, code: str) -> GlobalExperimentGroup | None: ...

    def save(self, item: GlobalExperimentGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalExperimentGroup]: ...


@dataclass
class MemoryGlobalExperimentGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalExperimentGroup]
    order: list[str]

    def find(self, code: str) -> GlobalExperimentGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalExperimentGroup) -> None:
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

    def list(self) -> list[GlobalExperimentGroup]:
        out: list[GlobalExperimentGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_experiment_group_store() -> GlobalExperimentGroupStore:
    return MemoryGlobalExperimentGroupStore(items={}, order=[])


@dataclass
class CachedGlobalExperimentGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalExperimentGroupStore
    entries: dict[str, GlobalExperimentGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalExperimentGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalExperimentGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalExperimentGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalExperimentGroup]:
        return self.inner.list()


def new_cached_global_experiment_group_store(
    inner: MemoryGlobalExperimentGroupStore,
    ttl: int,
    clock: Clock,
) -> GlobalExperimentGroupStore:
    return CachedGlobalExperimentGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalExperimentGroupQuery:
    """Selects global experiment groups. Empty fields match all."""

    channel: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalExperimentGroup) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalExperimentGroup]) -> list[GlobalExperimentGroup]:
        matched: list[GlobalExperimentGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_experiment_groups(
    store: GlobalExperimentGroupStore,
    query: GlobalExperimentGroupQuery,
) -> list[GlobalExperimentGroup]:
    return query.apply(store.list())


class GlobalExperimentGroupFactor(Protocol):
    """One step of the global experiment group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalExperimentGroup, value: float) -> float: ...


@dataclass
class TieredGlobalExperimentGroupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalExperimentGroup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumGlobalExperimentGroupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalExperimentGroup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapGlobalExperimentGroupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalExperimentGroup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentGlobalExperimentGroupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalExperimentGroup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedGlobalExperimentGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalExperimentGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ChannelGlobalExperimentGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: GlobalExperimentGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class GlobalExperimentGroupEngine:
    """Runs the global experiment group steps in order and keeps a trace of each."""

    steps: list[GlobalExperimentGroupFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GlobalExperimentGroup) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalExperimentGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_global_experiment_group_engine(flags: Registry) -> GlobalExperimentGroupEngine:
    return GlobalExperimentGroupEngine(
        steps=[TieredGlobalExperimentGroupAdjuster(bounds=[172.0, 9220.0], rates=[0.87, 0.97]), MinimumGlobalExperimentGroupAdjuster(minimum=45.6), CapGlobalExperimentGroupAdjuster(cap=18520.0), PercentGlobalExperimentGroupAdjuster(percent=-24.0), FlaggedGlobalExperimentGroupAdjuster(flags=flags, flag="global-experiment-group-fallback", percent=4.9), ChannelGlobalExperimentGroupAdjuster(factors={"north": 1.17, "online": 0.88, "east": 0.73})],
        trace=[],
        floor=0.1,
        ceiling=49138.1,
    )


@dataclass
class GlobalExperimentGroupView:
    """How screens and exports show a global experiment group."""

    code: str
    label: str
    channel: str
    updated_at_text: str
    rate_text: str
    accuracy: str
    cost: str
    feature_name: str
    status_label: str


def to_global_experiment_group_view(item: GlobalExperimentGroup) -> GlobalExperimentGroupView:
    return GlobalExperimentGroupView(
        code=truncate(item.code, 40),
        label=item.label,
        channel=truncate(item.channel, 64),
        updated_at_text=str(item.updated_at),
        rate_text=format(item.rate, ".2f"),
        accuracy=format(item.accuracy, ".2f"),
        cost=format(item.cost, ".2f"),
        feature_name=item.feature_name,
        status_label=f"{item.status}".upper(),
    )


def to_global_experiment_group_views(items: list[GlobalExperimentGroup]) -> list[GlobalExperimentGroupView]:
    views: list[GlobalExperimentGroupView] = []
    for item in items:
        views.append(to_global_experiment_group_view(item))
    return views


def sum_global_experiment_group_view(view: GlobalExperimentGroupView) -> float:
    parsed_updated_at = int(view.updated_at_text)
    parsed_rate = float(view.rate_text)
    parsed_accuracy = float(view.accuracy)
    return float(parsed_updated_at) + parsed_rate + parsed_accuracy


@dataclass
class GlobalExperimentGroupReport:
    """Totals of global experiment groups by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_global_experiment_group_report(
    title: str,
    items: list[GlobalExperimentGroup],
    clock: Clock,
) -> GlobalExperimentGroupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_exposure()
        counts[key] = counts.get(key, 0) + 1
    return GlobalExperimentGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlobalExperimentGroupService:
    """Moves global experiment groups through their life cycle and keeps a journal of what it did."""

    store: GlobalExperimentGroupStore
    validator: GlobalExperimentGroupValidator
    clock: Clock
    journal: list[str]
    engine: GlobalExperimentGroupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global experiment group {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalExperimentGroupStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global experiment group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalExperimentGroupStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global experiment group {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_global_experiment_group_service(
    store: GlobalExperimentGroupStore,
    clock: Clock,
    flags: Registry,
) -> GlobalExperimentGroupService:
    return GlobalExperimentGroupService(
        store=store,
        validator=default_global_experiment_group_validator(),
        clock=clock,
        journal=[],
        engine=default_global_experiment_group_engine(flags),
    )


def merge_global_experiment_group_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def global_experiment_group_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_global_experiment_group(score: float) -> str:
    """Names the band a global experiment group score falls in."""
    if score < 4.8:
        return "critical"
    if score < 30.5:
        return "low"
    if score < 31.5:
        return "medium"
    if score < 62.7:
        return "minimal"
    return "watch"


def global_experiment_group_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 56144.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 56144.0:
            break
        spent += amount
        accepted += 1
    return accepted
