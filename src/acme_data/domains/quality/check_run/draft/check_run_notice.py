"""Check run notices: the record, its stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class CheckRunNoticeStatus(StrEnum):
    """Where a check run notice is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class CheckRunNotice:
    """The record of a check run notice and its current status."""

    code: str
    label: str
    discount: float
    column: str
    title: str
    amount: float
    phone: str
    segment: str
    status: CheckRunNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CheckRunNoticeStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: CheckRunNoticeStatus) -> bool:
        match self.status:
            case CheckRunNoticeStatus.CREATED:
                return next_ == CheckRunNoticeStatus.VALIDATED or next_ == CheckRunNoticeStatus.RETIRED
            case CheckRunNoticeStatus.VALIDATED:
                return next_ == CheckRunNoticeStatus.PUBLISHED or next_ == CheckRunNoticeStatus.RETIRED
            case CheckRunNoticeStatus.PUBLISHED:
                return next_ == CheckRunNoticeStatus.RETIRED
        return False

    def move_to(self, next_: CheckRunNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"check run notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'check run notice'} {self.code}"

    def weighted_value(self) -> float:
        return round(self.amount - self.discount, 2)

    def copy(self) -> CheckRunNotice:
        return CheckRunNotice(
            code=self.code,
            label=self.label,
            discount=self.discount,
            column=self.column,
            title=self.title,
            amount=self.amount,
            phone=self.phone,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_check_run_notice(code: str, label: str) -> CheckRunNotice:
    """Starts a check run notice in status created."""
    return CheckRunNotice(
        code=code,
        label=label,
        discount=0.0,
        column="",
        title="",
        amount=0.0,
        phone="",
        segment="",
        status=CheckRunNoticeStatus.CREATED,
    )


class CheckRunNoticeStore(Protocol):
    """Keeps check run notices by code."""

    def find(self, code: str) -> CheckRunNotice | None: ...

    def save(self, item: CheckRunNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CheckRunNotice]: ...


@dataclass
class MemoryCheckRunNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CheckRunNotice]
    order: list[str]

    def find(self, code: str) -> CheckRunNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CheckRunNotice) -> None:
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

    def list(self) -> list[CheckRunNotice]:
        out: list[CheckRunNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_check_run_notice_store() -> CheckRunNoticeStore:
    return MemoryCheckRunNoticeStore(items={}, order=[])


@dataclass
class CachedCheckRunNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCheckRunNoticeStore
    entries: dict[str, CheckRunNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CheckRunNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CheckRunNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CheckRunNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CheckRunNotice]:
        return self.inner.list()


def new_cached_check_run_notice_store(
    inner: MemoryCheckRunNoticeStore,
    ttl: int,
    clock: Clock,
) -> CheckRunNoticeStore:
    return CachedCheckRunNoticeStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CheckRunNoticeQuery:
    """Selects check run notices. Empty fields match all."""

    segment: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: CheckRunNotice) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CheckRunNotice]) -> list[CheckRunNotice]:
        matched: list[CheckRunNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_check_run_notices(store: CheckRunNoticeStore, query: CheckRunNoticeQuery) -> list[CheckRunNotice]:
    return query.apply(store.list())


class CheckRunNoticeFactor(Protocol):
    """One step of the check run notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CheckRunNotice, value: float) -> float: ...


@dataclass
class CheckRunNoticeAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: CheckRunNotice, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class SegmentCheckRunNoticeAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: CheckRunNotice, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingCheckRunNoticeAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CheckRunNotice, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedCheckRunNoticeAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CheckRunNotice, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredCheckRunNoticeAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CheckRunNotice, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CheckRunNoticeEngine:
    """Runs the check run notice steps in order and keeps a trace of each."""

    steps: list[CheckRunNoticeFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CheckRunNotice) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CheckRunNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_check_run_notice_engine(flags: Registry) -> CheckRunNoticeEngine:
    return CheckRunNoticeEngine(
        steps=[CheckRunNoticeAmountOffsetAdjuster(weight=0.81), SegmentCheckRunNoticeAdjuster(factors={"online": 0.88, "west": 0.82}), RoundingCheckRunNoticeAdjuster(step=0.25), FlaggedCheckRunNoticeAdjuster(flags=flags, flag="check-run-notice-primary", percent=-9.6), TieredCheckRunNoticeAdjuster(bounds=[657.0, 5107.0, 7846.0, 8018.0], rates=[1.03, 0.87, 0.97, 0.9])],
        trace=[],
        floor=1.9,
        ceiling=4481.0,
    )


def probe_check_run_notice() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("check-run-notice")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_check_run_notice(score: float) -> str:
    """Names the band a check run notice score falls in."""
    if score < 19.5:
        return "high"
    if score < 24.6:
        return "watch"
    if score < 76.0:
        return "ok"
    return "low"


def check_run_notice_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 35122.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 35122.0:
            break
        spent += amount
        accepted += 1
    return accepted


def check_run_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.75
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
