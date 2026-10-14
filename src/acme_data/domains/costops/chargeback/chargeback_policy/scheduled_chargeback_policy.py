"""Scheduled chargeback policies: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledChargebackPolicyStatus(StrEnum):
    """Where a scheduled chargeback policy is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ScheduledChargebackPolicy:
    """A scheduled chargeback policy as the chargeback team keeps it."""

    code: str
    title: str
    locale: str
    visible: bool
    channel: str
    country: str
    null_ratio: float
    ratio: float
    status: ScheduledChargebackPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledChargebackPolicyStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ScheduledChargebackPolicyStatus) -> bool:
        match self.status:
            case ScheduledChargebackPolicyStatus.PLANNED:
                match next_:
                    case ScheduledChargebackPolicyStatus.COMPLETED | ScheduledChargebackPolicyStatus.CANCELLED:
                        return True
                return False
            case ScheduledChargebackPolicyStatus.SCHEDULED:
                match next_:
                    case ScheduledChargebackPolicyStatus.COMPLETED | ScheduledChargebackPolicyStatus.CANCELLED:
                        return True
                return False
            case ScheduledChargebackPolicyStatus.IN_PROGRESS:
                return next_ == ScheduledChargebackPolicyStatus.COMPLETED
            case ScheduledChargebackPolicyStatus.COMPLETED:
                return next_ == ScheduledChargebackPolicyStatus.CANCELLED
        return False

    def move_to(self, next_: ScheduledChargebackPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled chargeback policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'scheduled chargeback policy'} {self.code}"

    def projected_value(self) -> float:
        return round(self.ratio * self.null_ratio, 2)

    def copy(self) -> ScheduledChargebackPolicy:
        return ScheduledChargebackPolicy(
            code=self.code,
            title=self.title,
            locale=self.locale,
            visible=self.visible,
            channel=self.channel,
            country=self.country,
            null_ratio=self.null_ratio,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_scheduled_chargeback_policy(code: str, title: str) -> ScheduledChargebackPolicy:
    """Starts a scheduled chargeback policy in status planned."""
    return ScheduledChargebackPolicy(
        code=code,
        title=title,
        locale="",
        visible=False,
        channel="",
        country="",
        null_ratio=0.0,
        ratio=0.0,
        status=ScheduledChargebackPolicyStatus.PLANNED,
    )


class ScheduledChargebackPolicyRule(Protocol):
    """A rule a scheduled chargeback policy must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledChargebackPolicy) -> list[str]: ...


@dataclass
class ScheduledChargebackPolicyLocaleLengthRule:
    max_length: int

    def check(self, item: ScheduledChargebackPolicy) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledChargebackPolicyRequiredChannelRule:
    message: str

    def check(self, item: ScheduledChargebackPolicy) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledChargebackPolicyAllowedChannelRule:
    allowed: list[str]

    def check(self, item: ScheduledChargebackPolicy) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.channel) in self.allowed:
            return [f"channel {item.channel} is out of range"]
        return []


@dataclass
class ScheduledChargebackPolicyNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledChargebackPolicy) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledChargebackPolicyRequiredCodeRule:
    message: str

    def check(self, item: ScheduledChargebackPolicy) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledChargebackPolicyCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledChargebackPolicy) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledChargebackPolicyValidator:
    """Runs every rule of a scheduled chargeback policy."""

    rules: list[ScheduledChargebackPolicyRule]

    def validate(self, item: ScheduledChargebackPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledChargebackPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledChargebackPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_chargeback_policy_validator() -> ScheduledChargebackPolicyValidator:
    return ScheduledChargebackPolicyValidator(
        rules=[ScheduledChargebackPolicyLocaleLengthRule(max_length=120), ScheduledChargebackPolicyRequiredChannelRule(message="scheduled chargeback policy needs a value"), ScheduledChargebackPolicyAllowedChannelRule(allowed=["batched", "default"]), ScheduledChargebackPolicyNullRatioRangeRule(min=0.7, max=669.1), ScheduledChargebackPolicyRequiredCodeRule(message="scheduled chargeback policy needs a value"), ScheduledChargebackPolicyCodeLengthRule(max_length=64)],
    )


class ScheduledChargebackPolicyStore(Protocol):
    """Keeps scheduled chargeback policies by code."""

    def find(self, code: str) -> ScheduledChargebackPolicy | None: ...

    def save(self, item: ScheduledChargebackPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledChargebackPolicy]: ...


@dataclass
class MemoryScheduledChargebackPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledChargebackPolicy]
    order: list[str]

    def find(self, code: str) -> ScheduledChargebackPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledChargebackPolicy) -> None:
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

    def list(self) -> list[ScheduledChargebackPolicy]:
        out: list[ScheduledChargebackPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_chargeback_policy_store() -> ScheduledChargebackPolicyStore:
    return MemoryScheduledChargebackPolicyStore(items={}, order=[])


@dataclass
class CachedScheduledChargebackPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledChargebackPolicyStore
    entries: dict[str, ScheduledChargebackPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledChargebackPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledChargebackPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledChargebackPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledChargebackPolicy]:
        return self.inner.list()


def new_cached_scheduled_chargeback_policy_store(
    inner: MemoryScheduledChargebackPolicyStore,
    ttl: int,
    clock: Clock,
) -> ScheduledChargebackPolicyStore:
    return CachedScheduledChargebackPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledChargebackPolicyQuery:
    """Selects scheduled chargeback policies. Empty fields match all."""

    locale: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledChargebackPolicy) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledChargebackPolicy]) -> list[ScheduledChargebackPolicy]:
        matched: list[ScheduledChargebackPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_chargeback_policies(
    store: ScheduledChargebackPolicyStore,
    query: ScheduledChargebackPolicyQuery,
) -> list[ScheduledChargebackPolicy]:
    return query.apply(store.list())


class ScheduledChargebackPolicyAdjuster(Protocol):
    """One step of the scheduled chargeback policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledChargebackPolicy, value: float) -> float: ...


@dataclass
class RoundingScheduledChargebackPolicyAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledChargebackPolicy, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredScheduledChargebackPolicyAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledChargebackPolicy, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapScheduledChargebackPolicyAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledChargebackPolicy, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumScheduledChargebackPolicyAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledChargebackPolicy, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ScheduledChargebackPolicyRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ratio times {self.weight}"

    def adjust(self, item: ScheduledChargebackPolicy, value: float) -> float:
        return value + item.ratio * self.weight


@dataclass
class ScheduledChargebackPolicyEngine:
    """Runs the scheduled chargeback policy steps in order and keeps a trace of each."""

    steps: list[ScheduledChargebackPolicyAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ScheduledChargebackPolicy) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledChargebackPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_scheduled_chargeback_policy_engine() -> ScheduledChargebackPolicyEngine:
    return ScheduledChargebackPolicyEngine(
        steps=[RoundingScheduledChargebackPolicyAdjuster(step=0.1), TieredScheduledChargebackPolicyAdjuster(bounds=[124.0, 5533.0, 8667.0], rates=[1.02, 0.89, 0.96]), CapScheduledChargebackPolicyAdjuster(cap=28557.0), MinimumScheduledChargebackPolicyAdjuster(minimum=31.6), ScheduledChargebackPolicyRatioOffsetAdjuster(weight=0.87)],
        trace=[],
        floor=3.4,
        ceiling=46949.1,
    )


@dataclass
class ScheduledChargebackPolicyReport:
    """Totals of scheduled chargeback policies by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_scheduled_chargeback_policy_report(
    title: str,
    items: list[ScheduledChargebackPolicy],
    clock: Clock,
) -> ScheduledChargebackPolicyReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledChargebackPolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def scheduled_chargeback_policy_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def scheduled_chargeback_policy_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.29
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
