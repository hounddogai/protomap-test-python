"""Variant notices: the record, its validation rules, stores, calculation, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.metric.mapping.metric_plan import metric_plan_bucket
from acme_data.domains.experimentation.metric.mapping.metric_segment import MetricSegment
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class VariantNoticeStatus(StrEnum):
    """Where a variant notice is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class VariantNotice:
    """One variant notice, with what the planners need to act on it."""

    code: str
    title: str
    phone: str
    locale: str
    ends_at: int
    grace_days: int
    row_count: int
    amount: float
    channel: str
    active: bool
    country: str
    status: VariantNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case VariantNoticeStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: VariantNoticeStatus) -> bool:
        match self.status:
            case VariantNoticeStatus.NEW:
                match next_:
                    case VariantNoticeStatus.FAILED:
                        return True
                return False
            case VariantNoticeStatus.QUEUED:
                return next_ == VariantNoticeStatus.RUNNING
            case VariantNoticeStatus.RUNNING:
                return next_ == VariantNoticeStatus.DONE
            case VariantNoticeStatus.DONE:
                match next_:
                    case VariantNoticeStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: VariantNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"variant notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def weighted_volume(self) -> float:
        return round(self.amount + float(self.ends_at), 2)

    def copy(self) -> VariantNotice:
        return VariantNotice(
            code=self.code,
            title=self.title,
            phone=self.phone,
            locale=self.locale,
            ends_at=self.ends_at,
            grace_days=self.grace_days,
            row_count=self.row_count,
            amount=self.amount,
            channel=self.channel,
            active=self.active,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_variant_notice(code: str, title: str) -> VariantNotice:
    """Starts a variant notice in status new."""
    return VariantNotice(
        code=code,
        title=title,
        phone="",
        locale="",
        ends_at=0,
        grace_days=0,
        row_count=0,
        amount=0.0,
        channel="",
        active=False,
        country="",
        status=VariantNoticeStatus.NEW,
    )


class VariantNoticeRule(Protocol):
    """A rule a variant notice must pass. Check returns its problems, or none."""

    def check(self, item: VariantNotice) -> list[str]: ...


@dataclass
class VariantNoticeGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: VariantNotice) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class VariantNoticeRequiredCodeRule:
    message: str

    def check(self, item: VariantNotice) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class VariantNoticeAllowedCountryRule:
    allowed: list[str]

    def check(self, item: VariantNotice) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.country) in self.allowed:
            return [f"country {item.country} is not allowed"]
        return []


@dataclass
class VariantNoticeValidator:
    """Runs every rule of a variant notice."""

    rules: list[VariantNoticeRule]

    def validate(self, item: VariantNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: VariantNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[VariantNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_variant_notice_validator() -> VariantNoticeValidator:
    return VariantNoticeValidator(
        rules=[VariantNoticeGraceDaysRangeRule(min=80, max=120), VariantNoticeRequiredCodeRule(message="variant notice needs an entry"), VariantNoticeAllowedCountryRule(allowed=[])],
    )


class VariantNoticeStore(Protocol):
    """Keeps variant notices by code."""

    def find(self, code: str) -> VariantNotice | None: ...

    def save(self, item: VariantNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[VariantNotice]: ...


@dataclass
class MemoryVariantNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, VariantNotice]
    order: list[str]

    def find(self, code: str) -> VariantNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: VariantNotice) -> None:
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

    def list(self) -> list[VariantNotice]:
        out: list[VariantNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_variant_notice_store() -> VariantNoticeStore:
    return MemoryVariantNoticeStore(items={}, order=[])


@dataclass
class CachedVariantNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryVariantNoticeStore
    entries: dict[str, VariantNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> VariantNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> VariantNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: VariantNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[VariantNotice]:
        return self.inner.list()


def new_cached_variant_notice_store(inner: MemoryVariantNoticeStore, ttl: int, clock: Clock) -> VariantNoticeStore:
    return CachedVariantNoticeStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class VariantNoticeQuery:
    """Selects variant notices. Empty fields match all."""

    locale: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: VariantNotice) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[VariantNotice]) -> list[VariantNotice]:
        matched: list[VariantNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_variant_notices(store: VariantNoticeStore, query: VariantNoticeQuery) -> list[VariantNotice]:
    return query.apply(store.list())


class VariantNoticeAdjuster(Protocol):
    """One step of the variant notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: VariantNotice, value: float) -> float: ...


@dataclass
class FlaggedVariantNoticeAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: VariantNotice, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LocaleVariantNoticeAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: VariantNotice, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class VariantNoticeRowCountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus row count times {self.weight}"

    def adjust(self, item: VariantNotice, value: float) -> float:
        return value + float(item.row_count) * self.weight


@dataclass
class PercentVariantNoticeAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: VariantNotice, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class VariantNoticeEngine:
    """Runs the variant notice steps in order and keeps a trace of each."""

    steps: list[VariantNoticeAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: VariantNotice) -> float:
        current = item.weighted_volume()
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

    def evaluate_all(self, items: list[VariantNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_variant_notice_engine(flags: Registry) -> VariantNoticeEngine:
    return VariantNoticeEngine(
        steps=[FlaggedVariantNoticeAdjuster(flags=flags, flag="variant-notice-regional", percent=0.3), LocaleVariantNoticeAdjuster(factors={"retail": 0.84, "east": 0.72}), VariantNoticeRowCountOffsetAdjuster(weight=0.18), PercentVariantNoticeAdjuster(percent=-18.3)],
        trace=[],
        floor=3.1,
        ceiling=94199.7,
    )


@dataclass
class VariantNoticeService:
    """Moves variant notices through their life cycle and keeps a journal of what it did."""

    store: VariantNoticeStore
    validator: VariantNoticeValidator
    clock: Clock
    journal: list[str]
    engine: VariantNoticeEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"variant notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(VariantNoticeStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"variant notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(VariantNoticeStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"variant notice {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_variant_notice_service(store: VariantNoticeStore, clock: Clock, flags: Registry) -> VariantNoticeService:
    return VariantNoticeService(
        store=store,
        validator=default_variant_notice_validator(),
        clock=clock,
        journal=[],
        engine=default_variant_notice_engine(flags),
    )


def variant_notice_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def classify_variant_notice(score: float) -> str:
    """Names the band a variant notice score falls in."""
    if score < 77.4:
        return "minimal"
    if score < 81.2:
        return "ok"
    if score < 98.5:
        return "critical"
    return "medium"


def variant_notice_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def summarize_metric_segments_for_notice(items: list[MetricSegment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_variant_notices_from_segment(items: list[MetricSegment]) -> list[VariantNotice]:
    out: list[VariantNotice] = []
    for item in items:
        derived = new_variant_notice(item.code + "-plan", item.label())
        out.append(derived)
    return out


def balance_variant_notice(item: VariantNotice) -> str:
    return metric_plan_bucket(item.weighted_volume())
