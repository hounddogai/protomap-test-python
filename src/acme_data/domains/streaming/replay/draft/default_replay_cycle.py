"""Default replay cycles: the record, its stores, calculation, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.replay.notice.manual_replay_group import ManualReplayGroup
from acme_data.domains.streaming.replay.notice.replay_estimate import replay_estimate_weight
from acme_data.domains.streaming.topic.variance.topic_baseline import TopicBaseline
from acme_data.domains.streaming.topic.variance.topic_mapping import topic_mapping_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultReplayCycleStatus(StrEnum):
    """Where a default replay cycle is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class DefaultReplayCycle:
    """A default replay cycle. Its code is unique within a tenant."""

    code: str
    title: str
    summary: str
    minimum: float
    window_days: int
    sample_rate: float
    status: DefaultReplayCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultReplayCycleStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: DefaultReplayCycleStatus) -> bool:
        match self.status:
            case DefaultReplayCycleStatus.DRAFT:
                return next_ == DefaultReplayCycleStatus.ACTIVE or next_ == DefaultReplayCycleStatus.CLOSED
            case DefaultReplayCycleStatus.PENDING:
                match next_:
                    case DefaultReplayCycleStatus.SUSPENDED | DefaultReplayCycleStatus.CLOSED:
                        return True
                return False
            case DefaultReplayCycleStatus.ACTIVE:
                match next_:
                    case DefaultReplayCycleStatus.SUSPENDED | DefaultReplayCycleStatus.CLOSED:
                        return True
                return False
            case DefaultReplayCycleStatus.SUSPENDED:
                match next_:
                    case DefaultReplayCycleStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultReplayCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default replay cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'default replay cycle'} {self.code}"

    def net_volume(self) -> float:
        return round(self.sample_rate + self.minimum, 2)

    def copy(self) -> DefaultReplayCycle:
        return DefaultReplayCycle(
            code=self.code,
            title=self.title,
            summary=self.summary,
            minimum=self.minimum,
            window_days=self.window_days,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_default_replay_cycle(code: str, title: str) -> DefaultReplayCycle:
    """Starts a default replay cycle in status draft."""
    return DefaultReplayCycle(
        code=code,
        title=title,
        summary="",
        minimum=0.0,
        window_days=0,
        sample_rate=0.0,
        status=DefaultReplayCycleStatus.DRAFT,
    )


class DefaultReplayCycleStore(Protocol):
    """Keeps default replay cycles by code."""

    def find(self, code: str) -> DefaultReplayCycle | None: ...

    def save(self, item: DefaultReplayCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultReplayCycle]: ...


@dataclass
class MemoryDefaultReplayCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultReplayCycle]
    order: list[str]

    def find(self, code: str) -> DefaultReplayCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultReplayCycle) -> None:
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

    def list(self) -> list[DefaultReplayCycle]:
        out: list[DefaultReplayCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_replay_cycle_store() -> DefaultReplayCycleStore:
    return MemoryDefaultReplayCycleStore(items={}, order=[])


@dataclass
class CachedDefaultReplayCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultReplayCycleStore
    entries: dict[str, DefaultReplayCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultReplayCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultReplayCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultReplayCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultReplayCycle]:
        return self.inner.list()


def new_cached_default_replay_cycle_store(
    inner: MemoryDefaultReplayCycleStore,
    ttl: int,
    clock: Clock,
) -> DefaultReplayCycleStore:
    return CachedDefaultReplayCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultReplayCycleQuery:
    """Selects default replay cycles. Empty fields match all."""

    title: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultReplayCycle) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultReplayCycle]) -> list[DefaultReplayCycle]:
        matched: list[DefaultReplayCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_replay_cycles(
    store: DefaultReplayCycleStore,
    query: DefaultReplayCycleQuery,
) -> list[DefaultReplayCycle]:
    return query.apply(store.list())


class DefaultReplayCycleFactor(Protocol):
    """One step of the default replay cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultReplayCycle, value: float) -> float: ...


@dataclass
class RoundingDefaultReplayCycleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultReplayCycle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedDefaultReplayCycleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultReplayCycle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredDefaultReplayCycleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultReplayCycle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TitleDefaultReplayCycleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: DefaultReplayCycle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentDefaultReplayCycleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultReplayCycle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapDefaultReplayCycleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultReplayCycle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class DefaultReplayCycleEngine:
    """Runs the default replay cycle steps in order and keeps a trace of each."""

    steps: list[DefaultReplayCycleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DefaultReplayCycle) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultReplayCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_default_replay_cycle_engine(flags: Registry) -> DefaultReplayCycleEngine:
    return DefaultReplayCycleEngine(
        steps=[RoundingDefaultReplayCycleAdjuster(step=5.0), FlaggedDefaultReplayCycleAdjuster(flags=flags, flag="default-replay-cycle-seasonal", percent=8.5), TieredDefaultReplayCycleAdjuster(bounds=[3315.0, 5293.0, 8714.0], rates=[0.8, 1.1, 1.03]), TitleDefaultReplayCycleAdjuster(factors={"central": 1.39, "east": 1.26}), PercentDefaultReplayCycleAdjuster(percent=-8.2), CapDefaultReplayCycleAdjuster(cap=43708.0)],
        trace=[],
        floor=4.2,
        ceiling=75719.6,
    )


@dataclass
class DefaultReplayCycleReport:
    """Totals of default replay cycles by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_default_replay_cycle_report(
    title: str,
    items: list[DefaultReplayCycle],
    clock: Clock,
) -> DefaultReplayCycleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_volume()
        counts[key] = counts.get(key, 0) + 1
    return DefaultReplayCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_default_replay_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-replay-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def default_replay_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 4723.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 4723.0:
            break
        spent += amount
        accepted += 1
    return accepted


def default_replay_cycle_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_default_replay_cycle(score: float) -> str:
    """Names the band a default replay cycle score falls in."""
    if score < 4.4:
        return "elevated"
    if score < 14.4:
        return "watch"
    if score < 38.4:
        return "critical"
    return "high"


def summarize_topic_baselines_for_cycle(items: list[TopicBaseline]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_default_replay_cycles_from_baseline(items: list[TopicBaseline]) -> list[DefaultReplayCycle]:
    out: list[DefaultReplayCycle] = []
    for item in items:
        derived = new_default_replay_cycle(item.code + "-copy", item.label())
        out.append(derived)
    return out


def merge_default_replay_cycle(item: DefaultReplayCycle) -> float:
    return topic_mapping_weight(1, True)


def summarize_manual_replay_groups_for_cycle(items: list[ManualReplayGroup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_default_replay_cycles_from_group(items: list[ManualReplayGroup]) -> list[DefaultReplayCycle]:
    out: list[DefaultReplayCycle] = []
    for item in items:
        derived = new_default_replay_cycle(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def estimate_default_replay_cycle(item: DefaultReplayCycle) -> float:
    return replay_estimate_weight(6, True)
