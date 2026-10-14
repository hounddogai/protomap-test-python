"""Partition plan groups: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.dead_letter.reservation.dead_letter_estimate import dead_letter_estimate_weight
from acme_data.domains.streaming.dead_letter.reservation.dead_letter_reservation import DeadLetterReservation
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class PartitionPlanGroupStatus(StrEnum):
    """Where a partition plan group is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PartitionPlanGroup:
    """One partition plan group, with what the planners need to act on it."""

    code: str
    title: str
    name: str
    capacity: int
    rate: float
    watermark: int
    status: PartitionPlanGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PartitionPlanGroupStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PartitionPlanGroupStatus) -> bool:
        match self.status:
            case PartitionPlanGroupStatus.NEW:
                return next_ == PartitionPlanGroupStatus.RUNNING or next_ == PartitionPlanGroupStatus.FAILED
            case PartitionPlanGroupStatus.QUEUED:
                match next_:
                    case PartitionPlanGroupStatus.DONE:
                        return True
                return False
            case PartitionPlanGroupStatus.RUNNING:
                match next_:
                    case PartitionPlanGroupStatus.DONE | PartitionPlanGroupStatus.FAILED:
                        return True
                return False
            case PartitionPlanGroupStatus.DONE:
                match next_:
                    case PartitionPlanGroupStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: PartitionPlanGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"partition plan group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'partition plan group'} {self.code}"

    def weighted_load(self) -> float:
        return round(self.rate + float(self.capacity), 2)

    def copy(self) -> PartitionPlanGroup:
        return PartitionPlanGroup(
            code=self.code,
            title=self.title,
            name=self.name,
            capacity=self.capacity,
            rate=self.rate,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_partition_plan_group(code: str, title: str) -> PartitionPlanGroup:
    """Starts a partition plan group in status new."""
    return PartitionPlanGroup(
        code=code,
        title=title,
        name="",
        capacity=0,
        rate=0.0,
        watermark=0,
        status=PartitionPlanGroupStatus.NEW,
    )


class PartitionPlanGroupRule(Protocol):
    """A rule a partition plan group must pass. Check returns its problems, or none."""

    def check(self, item: PartitionPlanGroup) -> list[str]: ...


@dataclass
class PartitionPlanGroupCapacityRangeRule:
    min: int
    max: int

    def check(self, item: PartitionPlanGroup) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PartitionPlanGroupNameLengthRule:
    max_length: int

    def check(self, item: PartitionPlanGroup) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PartitionPlanGroupAllowedTitleRule:
    allowed: list[str]

    def check(self, item: PartitionPlanGroup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is missing"]
        return []


@dataclass
class PartitionPlanGroupRateRangeRule:
    min: float
    max: float

    def check(self, item: PartitionPlanGroup) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class PartitionPlanGroupRequiredNameRule:
    message: str

    def check(self, item: PartitionPlanGroup) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PartitionPlanGroupCodePrefixRule:
    prefix: str

    def check(self, item: PartitionPlanGroup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PartitionPlanGroupValidator:
    """Runs every rule of a partition plan group."""

    rules: list[PartitionPlanGroupRule]

    def validate(self, item: PartitionPlanGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PartitionPlanGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PartitionPlanGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_partition_plan_group_validator() -> PartitionPlanGroupValidator:
    return PartitionPlanGroupValidator(
        rules=[PartitionPlanGroupCapacityRangeRule(min=16, max=255), PartitionPlanGroupNameLengthRule(max_length=3600), PartitionPlanGroupAllowedTitleRule(allowed=[]), PartitionPlanGroupRateRangeRule(min=1.0, max=1996.6), PartitionPlanGroupRequiredNameRule(message="partition plan group needs an entry"), PartitionPlanGroupCodePrefixRule(prefix="Q")],
    )


class PartitionPlanGroupStore(Protocol):
    """Keeps partition plan groups by code."""

    def find(self, code: str) -> PartitionPlanGroup | None: ...

    def save(self, item: PartitionPlanGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PartitionPlanGroup]: ...


@dataclass
class MemoryPartitionPlanGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PartitionPlanGroup]
    order: list[str]

    def find(self, code: str) -> PartitionPlanGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PartitionPlanGroup) -> None:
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

    def list(self) -> list[PartitionPlanGroup]:
        out: list[PartitionPlanGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_partition_plan_group_store() -> PartitionPlanGroupStore:
    return MemoryPartitionPlanGroupStore(items={}, order=[])


@dataclass
class CachedPartitionPlanGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPartitionPlanGroupStore
    entries: dict[str, PartitionPlanGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PartitionPlanGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PartitionPlanGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PartitionPlanGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PartitionPlanGroup]:
        return self.inner.list()


def new_cached_partition_plan_group_store(
    inner: MemoryPartitionPlanGroupStore,
    ttl: int,
    clock: Clock,
) -> PartitionPlanGroupStore:
    return CachedPartitionPlanGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PartitionPlanGroupQuery:
    """Selects partition plan groups. Empty fields match all."""

    title: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: PartitionPlanGroup) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PartitionPlanGroup]) -> list[PartitionPlanGroup]:
        matched: list[PartitionPlanGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_partition_plan_groups(
    store: PartitionPlanGroupStore,
    query: PartitionPlanGroupQuery,
) -> list[PartitionPlanGroup]:
    return query.apply(store.list())


class PartitionPlanGroupAdjuster(Protocol):
    """One step of the partition plan group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PartitionPlanGroup, value: float) -> float: ...


@dataclass
class PercentPartitionPlanGroupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PartitionPlanGroup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitlePartitionPlanGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: PartitionPlanGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingPartitionPlanGroupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PartitionPlanGroup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredPartitionPlanGroupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PartitionPlanGroup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedPartitionPlanGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PartitionPlanGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PartitionPlanGroupRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: PartitionPlanGroup, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class PartitionPlanGroupEngine:
    """Runs the partition plan group steps in order and keeps a trace of each."""

    steps: list[PartitionPlanGroupAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PartitionPlanGroup) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PartitionPlanGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_partition_plan_group_engine(flags: Registry) -> PartitionPlanGroupEngine:
    return PartitionPlanGroupEngine(
        steps=[PercentPartitionPlanGroupAdjuster(percent=-8.5), TitlePartitionPlanGroupAdjuster(factors={"retail": 1.25, "central": 1.28}), RoundingPartitionPlanGroupAdjuster(step=5.0), TieredPartitionPlanGroupAdjuster(bounds=[4760.0, 5217.0, 5717.0], rates=[1.18, 1.01, 0.98]), FlaggedPartitionPlanGroupAdjuster(flags=flags, flag="partition-plan-group-weighted", percent=-0.8), PartitionPlanGroupRateOffsetAdjuster(weight=1.81)],
        trace=[],
        floor=4.2,
        ceiling=46047.6,
    )


@dataclass
class PartitionPlanGroupView:
    """How screens and exports show a partition plan group."""

    code: str
    title_text: str
    name: str
    capacity: str
    rate: str
    watermark_text: str
    status_label: str


def to_partition_plan_group_view(item: PartitionPlanGroup) -> PartitionPlanGroupView:
    return PartitionPlanGroupView(
        code=item.code,
        title_text=item.title,
        name=truncate(item.name, 120),
        capacity=str(item.capacity),
        rate=format(item.rate, ".2f"),
        watermark_text=str(item.watermark),
        status_label=f"{item.status}".upper(),
    )


def to_partition_plan_group_views(items: list[PartitionPlanGroup]) -> list[PartitionPlanGroupView]:
    views: list[PartitionPlanGroupView] = []
    for item in items:
        views.append(to_partition_plan_group_view(item))
    return views


def sum_partition_plan_group_view(view: PartitionPlanGroupView) -> float:
    parsed_capacity = int(view.capacity)
    parsed_rate = float(view.rate)
    parsed_watermark = int(view.watermark_text)
    return float(parsed_capacity) + parsed_rate + float(parsed_watermark)


@dataclass
class PartitionPlanGroupDesk:
    """Moves partition plan groups through their life cycle and keeps a journal of what it did."""

    store: PartitionPlanGroupStore
    validator: PartitionPlanGroupValidator
    clock: Clock
    journal: list[str]
    engine: PartitionPlanGroupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan group {code} not found")
        self.validator.require_valid(item)
        item.move_to(PartitionPlanGroupStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PartitionPlanGroupStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan group {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_partition_plan_group_desk(
    store: PartitionPlanGroupStore,
    clock: Clock,
    flags: Registry,
) -> PartitionPlanGroupDesk:
    return PartitionPlanGroupDesk(
        store=store,
        validator=default_partition_plan_group_validator(),
        clock=clock,
        journal=[],
        engine=default_partition_plan_group_engine(flags),
    )


def partition_plan_group_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.09
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def partition_plan_group_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 26229.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 26229.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_partition_plan_group() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("partition-plan-group")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_dead_letter_reservations_for_group(items: list[DeadLetterReservation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_partition_plan_groups_from_reservation(items: list[DeadLetterReservation]) -> list[PartitionPlanGroup]:
    out: list[PartitionPlanGroup] = []
    for item in items:
        derived = new_partition_plan_group(item.code + "-draft", item.label())
        out.append(derived)
    return out


def summarize_partition_plan_group(item: PartitionPlanGroup) -> float:
    return dead_letter_estimate_weight(3, True)
