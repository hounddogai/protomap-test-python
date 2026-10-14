"""Global consumer lag notices: the record, its validation rules, stores, calculation, views, reports, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.partition_plan.baseline.global_partition_plan_baseline import (
    GlobalPartitionPlanBaseline,
)
from acme_data.domains.streaming.partition_plan.baseline.global_partition_plan_record import (
    global_partition_plan_record_bucket,
)
from acme_data.domains.streaming.replay.replay_summary.lenient_replay_preference import (
    lenient_replay_preference_weight,
)
from acme_data.domains.streaming.replay.replay_summary.seasonal_replay_summary import SeasonalReplaySummary
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlobalConsumerLagNoticeStatus(StrEnum):
    """Where a global consumer lag notice is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class GlobalConsumerLagNotice:
    """A global consumer lag notice as the consumer lag team keeps it."""

    code: str
    name: str
    score: float
    watermark: int
    bytes_scanned: int
    capacity: int
    owner_id: str
    region: str
    updated_at: int
    approved: bool
    timezone: str
    status: GlobalConsumerLagNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalConsumerLagNoticeStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: GlobalConsumerLagNoticeStatus) -> bool:
        match self.status:
            case GlobalConsumerLagNoticeStatus.NEW:
                match next_:
                    case GlobalConsumerLagNoticeStatus.DONE | GlobalConsumerLagNoticeStatus.FAILED:
                        return True
                return False
            case GlobalConsumerLagNoticeStatus.QUEUED:
                return next_ == GlobalConsumerLagNoticeStatus.DONE or next_ == GlobalConsumerLagNoticeStatus.FAILED
            case GlobalConsumerLagNoticeStatus.RUNNING:
                match next_:
                    case GlobalConsumerLagNoticeStatus.DONE | GlobalConsumerLagNoticeStatus.FAILED:
                        return True
                return False
            case GlobalConsumerLagNoticeStatus.DONE:
                match next_:
                    case GlobalConsumerLagNoticeStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalConsumerLagNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global consumer lag notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def net_exposure(self) -> float:
        return round(float(self.watermark) * float(self.capacity), 2)

    def copy(self) -> GlobalConsumerLagNotice:
        return GlobalConsumerLagNotice(
            code=self.code,
            name=self.name,
            score=self.score,
            watermark=self.watermark,
            bytes_scanned=self.bytes_scanned,
            capacity=self.capacity,
            owner_id=self.owner_id,
            region=self.region,
            updated_at=self.updated_at,
            approved=self.approved,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_global_consumer_lag_notice(code: str, name: str) -> GlobalConsumerLagNotice:
    """Starts a global consumer lag notice in status new."""
    return GlobalConsumerLagNotice(
        code=code,
        name=name,
        score=0.0,
        watermark=0,
        bytes_scanned=0,
        capacity=0,
        owner_id="",
        region="",
        updated_at=0,
        approved=False,
        timezone="",
        status=GlobalConsumerLagNoticeStatus.NEW,
    )


class GlobalConsumerLagNoticeRule(Protocol):
    """A rule a global consumer lag notice must pass. Check returns its problems, or none."""

    def check(self, item: GlobalConsumerLagNotice) -> list[str]: ...


@dataclass
class GlobalConsumerLagNoticeApprovedGuardRule:
    limit: float

    def check(self, item: GlobalConsumerLagNotice) -> list[str]:
        if item.approved and item.score > self.limit:
            return [f"score {item.score} exceeds {self.limit} while approved"]
        return []


@dataclass
class GlobalConsumerLagNoticeRequiredCodeRule:
    message: str

    def check(self, item: GlobalConsumerLagNotice) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalConsumerLagNoticeBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: GlobalConsumerLagNotice) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalConsumerLagNoticeCodePrefixRule:
    prefix: str

    def check(self, item: GlobalConsumerLagNotice) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalConsumerLagNoticeRequiredNameRule:
    message: str

    def check(self, item: GlobalConsumerLagNotice) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalConsumerLagNoticeCapacityRangeRule:
    min: int
    max: int

    def check(self, item: GlobalConsumerLagNotice) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class GlobalConsumerLagNoticeValidator:
    """Runs every rule of a global consumer lag notice."""

    rules: list[GlobalConsumerLagNoticeRule]

    def validate(self, item: GlobalConsumerLagNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalConsumerLagNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalConsumerLagNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_consumer_lag_notice_validator() -> GlobalConsumerLagNoticeValidator:
    return GlobalConsumerLagNoticeValidator(
        rules=[GlobalConsumerLagNoticeApprovedGuardRule(limit=1.5), GlobalConsumerLagNoticeRequiredCodeRule(message="global consumer lag notice needs an entry"), GlobalConsumerLagNoticeBytesScannedRangeRule(min=80, max=86400), GlobalConsumerLagNoticeCodePrefixRule(prefix="OPS"), GlobalConsumerLagNoticeRequiredNameRule(message="global consumer lag notice needs a value"), GlobalConsumerLagNoticeCapacityRangeRule(min=120, max=1000)],
    )


class GlobalConsumerLagNoticeStore(Protocol):
    """Keeps global consumer lag notices by code."""

    def find(self, code: str) -> GlobalConsumerLagNotice | None: ...

    def save(self, item: GlobalConsumerLagNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalConsumerLagNotice]: ...


@dataclass
class MemoryGlobalConsumerLagNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalConsumerLagNotice]
    order: list[str]

    def find(self, code: str) -> GlobalConsumerLagNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalConsumerLagNotice) -> None:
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

    def list(self) -> list[GlobalConsumerLagNotice]:
        out: list[GlobalConsumerLagNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_consumer_lag_notice_store() -> GlobalConsumerLagNoticeStore:
    return MemoryGlobalConsumerLagNoticeStore(items={}, order=[])


@dataclass
class CachedGlobalConsumerLagNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalConsumerLagNoticeStore
    entries: dict[str, GlobalConsumerLagNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalConsumerLagNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalConsumerLagNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalConsumerLagNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalConsumerLagNotice]:
        return self.inner.list()


def new_cached_global_consumer_lag_notice_store(
    inner: MemoryGlobalConsumerLagNoticeStore,
    ttl: int,
    clock: Clock,
) -> GlobalConsumerLagNoticeStore:
    return CachedGlobalConsumerLagNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalConsumerLagNoticeQuery:
    """Selects global consumer lag notices. Empty fields match all."""

    region: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalConsumerLagNotice) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalConsumerLagNotice]) -> list[GlobalConsumerLagNotice]:
        matched: list[GlobalConsumerLagNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_consumer_lag_notices(
    store: GlobalConsumerLagNoticeStore,
    query: GlobalConsumerLagNoticeQuery,
) -> list[GlobalConsumerLagNotice]:
    return query.apply(store.list())


class GlobalConsumerLagNoticeStep(Protocol):
    """One step of the global consumer lag notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalConsumerLagNotice, value: float) -> float: ...


@dataclass
class TieredGlobalConsumerLagNoticeAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalConsumerLagNotice, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class GlobalConsumerLagNoticeUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: GlobalConsumerLagNotice, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class FlaggedGlobalConsumerLagNoticeAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalConsumerLagNotice, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionGlobalConsumerLagNoticeAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: GlobalConsumerLagNotice, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentGlobalConsumerLagNoticeAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalConsumerLagNotice, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalConsumerLagNoticeEngine:
    """Runs the global consumer lag notice steps in order and keeps a trace of each."""

    steps: list[GlobalConsumerLagNoticeStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GlobalConsumerLagNotice) -> float:
        current = item.net_exposure()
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

    def evaluate_all(self, items: list[GlobalConsumerLagNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_global_consumer_lag_notice_engine(flags: Registry) -> GlobalConsumerLagNoticeEngine:
    return GlobalConsumerLagNoticeEngine(
        steps=[TieredGlobalConsumerLagNoticeAdjuster(bounds=[222.0, 1930.0], rates=[1.14, 0.9]), GlobalConsumerLagNoticeUpdatedAtOffsetAdjuster(weight=0.46), FlaggedGlobalConsumerLagNoticeAdjuster(flags=flags, flag="global-consumer-lag-notice-tiered", percent=5.8), RegionGlobalConsumerLagNoticeAdjuster(factors={"west": 1.23}), PercentGlobalConsumerLagNoticeAdjuster(percent=24.1)],
        trace=[],
        floor=1.8,
        ceiling=23636.3,
    )


@dataclass
class GlobalConsumerLagNoticeView:
    """How screens and exports show a global consumer lag notice."""

    code: str
    name: str
    score_text: str
    watermark: str
    bytes_scanned_text: str
    capacity: str
    owner_id: str
    region: str
    updated_at: str
    approved: str
    timezone: str
    status_label: str


def to_global_consumer_lag_notice_view(item: GlobalConsumerLagNotice) -> GlobalConsumerLagNoticeView:
    return GlobalConsumerLagNoticeView(
        code=item.code,
        name=truncate(item.name, 40),
        score_text=format(item.score, ".2f"),
        watermark=str(item.watermark),
        bytes_scanned_text=str(item.bytes_scanned),
        capacity=str(item.capacity),
        owner_id=item.owner_id,
        region=item.region,
        updated_at=str(item.updated_at),
        approved=f"{item.approved}",
        timezone=truncate(item.timezone, 120),
        status_label=f"{item.status}".upper(),
    )


def to_global_consumer_lag_notice_views(items: list[GlobalConsumerLagNotice]) -> list[GlobalConsumerLagNoticeView]:
    views: list[GlobalConsumerLagNoticeView] = []
    for item in items:
        views.append(to_global_consumer_lag_notice_view(item))
    return views


def sum_global_consumer_lag_notice_view(view: GlobalConsumerLagNoticeView) -> float:
    parsed_score = float(view.score_text)
    parsed_watermark = int(view.watermark)
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    return parsed_score + float(parsed_watermark) + float(parsed_bytes_scanned)


@dataclass
class GlobalConsumerLagNoticeReport:
    """Totals of global consumer lag notices by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_global_consumer_lag_notice_report(
    title: str,
    items: list[GlobalConsumerLagNotice],
    clock: Clock,
) -> GlobalConsumerLagNoticeReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_exposure()
        counts[key] = counts.get(key, 0) + 1
    return GlobalConsumerLagNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def global_consumer_lag_notice_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def global_consumer_lag_notice_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def merge_global_consumer_lag_notice_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_global_partition_plan_baselines_for_notice(
    items: list[GlobalPartitionPlanBaseline],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_global_consumer_lag_notices_from_baseline(
    items: list[GlobalPartitionPlanBaseline],
) -> list[GlobalConsumerLagNotice]:
    out: list[GlobalConsumerLagNotice] = []
    for item in items:
        derived = new_global_consumer_lag_notice(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def normalize_global_consumer_lag_notice(item: GlobalConsumerLagNotice) -> str:
    return global_partition_plan_record_bucket(item.net_exposure())


def summarize_seasonal_replay_summaries_for_notice(items: list[SeasonalReplaySummary]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_global_consumer_lag_notices_from_summary(
    items: list[SeasonalReplaySummary],
) -> list[GlobalConsumerLagNotice]:
    out: list[GlobalConsumerLagNotice] = []
    for item in items:
        derived = new_global_consumer_lag_notice(item.code + "-plan", item.label())
        out.append(derived)
    return out


def merge_global_consumer_lag_notice(item: GlobalConsumerLagNotice) -> float:
    return lenient_replay_preference_weight(4, True)
