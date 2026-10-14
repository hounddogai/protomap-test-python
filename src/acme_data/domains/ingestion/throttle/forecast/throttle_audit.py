"""Throttle audits: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize, truncate


class ThrottleAuditStatus(StrEnum):
    """Where a throttle audit is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ThrottleAudit:
    """A throttle audit as the throttle team keeps it."""

    code: str
    title: str
    feature_name: str
    margin: float
    segment: str
    retries: int
    name: str
    capacity: int
    status: ThrottleAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ThrottleAuditStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ThrottleAuditStatus) -> bool:
        match self.status:
            case ThrottleAuditStatus.NEW:
                match next_:
                    case ThrottleAuditStatus.RUNNING | ThrottleAuditStatus.DONE:
                        return True
                return False
            case ThrottleAuditStatus.QUEUED:
                return next_ == ThrottleAuditStatus.RUNNING
            case ThrottleAuditStatus.RUNNING:
                match next_:
                    case ThrottleAuditStatus.DONE | ThrottleAuditStatus.FAILED:
                        return True
                return False
            case ThrottleAuditStatus.DONE:
                return next_ == ThrottleAuditStatus.FAILED
        return False

    def move_to(self, next_: ThrottleAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"throttle audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'throttle audit'} {self.code}"

    def adjusted_total(self) -> float:
        return round(self.margin * float(self.capacity), 2)

    def copy(self) -> ThrottleAudit:
        return ThrottleAudit(
            code=self.code,
            title=self.title,
            feature_name=self.feature_name,
            margin=self.margin,
            segment=self.segment,
            retries=self.retries,
            name=self.name,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_throttle_audit(code: str, title: str) -> ThrottleAudit:
    """Starts a throttle audit in status new."""
    return ThrottleAudit(
        code=code,
        title=title,
        feature_name="",
        margin=0.0,
        segment="",
        retries=0,
        name="",
        capacity=0,
        status=ThrottleAuditStatus.NEW,
    )


class ThrottleAuditRule(Protocol):
    """A rule a throttle audit must pass. Check returns its problems, or none."""

    def check(self, item: ThrottleAudit) -> list[str]: ...


@dataclass
class ThrottleAuditCodePrefixRule:
    prefix: str

    def check(self, item: ThrottleAudit) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ThrottleAuditRequiredFeatureNameRule:
    message: str

    def check(self, item: ThrottleAudit) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class ThrottleAuditSegmentLengthRule:
    max_length: int

    def check(self, item: ThrottleAudit) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ThrottleAuditCapacityRangeRule:
    min: int
    max: int

    def check(self, item: ThrottleAudit) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class ThrottleAuditRequiredSegmentRule:
    message: str

    def check(self, item: ThrottleAudit) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class ThrottleAuditCodeLengthRule:
    max_length: int

    def check(self, item: ThrottleAudit) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ThrottleAuditValidator:
    """Runs every rule of a throttle audit."""

    rules: list[ThrottleAuditRule]

    def validate(self, item: ThrottleAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ThrottleAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ThrottleAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_throttle_audit_validator() -> ThrottleAuditValidator:
    return ThrottleAuditValidator(
        rules=[ThrottleAuditCodePrefixRule(prefix="REF"), ThrottleAuditRequiredFeatureNameRule(message="throttle audit needs this field"), ThrottleAuditSegmentLengthRule(max_length=16), ThrottleAuditCapacityRangeRule(min=1000, max=86400), ThrottleAuditRequiredSegmentRule(message="throttle audit needs a value"), ThrottleAuditCodeLengthRule(max_length=64)],
    )


class ThrottleAuditStore(Protocol):
    """Keeps throttle audits by code."""

    def find(self, code: str) -> ThrottleAudit | None: ...

    def save(self, item: ThrottleAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ThrottleAudit]: ...


@dataclass
class MemoryThrottleAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ThrottleAudit]
    order: list[str]

    def find(self, code: str) -> ThrottleAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ThrottleAudit) -> None:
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

    def list(self) -> list[ThrottleAudit]:
        out: list[ThrottleAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_throttle_audit_store() -> ThrottleAuditStore:
    return MemoryThrottleAuditStore(items={}, order=[])


@dataclass
class CachedThrottleAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryThrottleAuditStore
    entries: dict[str, ThrottleAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ThrottleAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ThrottleAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ThrottleAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ThrottleAudit]:
        return self.inner.list()


def new_cached_throttle_audit_store(inner: MemoryThrottleAuditStore, ttl: int, clock: Clock) -> ThrottleAuditStore:
    return CachedThrottleAuditStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ThrottleAuditQuery:
    """Selects throttle audits. Empty fields match all."""

    segment: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ThrottleAudit) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ThrottleAudit]) -> list[ThrottleAudit]:
        matched: list[ThrottleAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_throttle_audits(store: ThrottleAuditStore, query: ThrottleAuditQuery) -> list[ThrottleAudit]:
    return query.apply(store.list())


class ThrottleAuditStep(Protocol):
    """One step of the throttle audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ThrottleAudit, value: float) -> float: ...


@dataclass
class TieredThrottleAuditAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ThrottleAudit, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumThrottleAuditAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ThrottleAudit, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedThrottleAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ThrottleAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SegmentThrottleAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: ThrottleAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ThrottleAuditEngine:
    """Runs the throttle audit steps in order and keeps a trace of each."""

    steps: list[ThrottleAuditStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ThrottleAudit) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ThrottleAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_throttle_audit_engine(flags: Registry) -> ThrottleAuditEngine:
    return ThrottleAuditEngine(
        steps=[TieredThrottleAuditAdjuster(bounds=[2623.0, 3326.0, 5380.0], rates=[0.99, 0.9, 1.0]), MinimumThrottleAuditAdjuster(minimum=9.9), FlaggedThrottleAuditAdjuster(flags=flags, flag="throttle-audit-capped", percent=-9.1), SegmentThrottleAuditAdjuster(factors={"central": 1.34, "west": 0.98})],
        trace=[],
        floor=0.3,
        ceiling=10135.8,
    )


@dataclass
class ThrottleAuditView:
    """How screens and exports show a throttle audit."""

    code_text: str
    title_text: str
    feature_name: str
    margin_text: str
    segment: str
    retries: str
    name_text: str
    capacity_text: str
    status_label: str


def to_throttle_audit_view(item: ThrottleAudit) -> ThrottleAuditView:
    return ThrottleAuditView(
        code_text=item.code,
        title_text=truncate(item.title, 80),
        feature_name=item.feature_name,
        margin_text=format(item.margin, ".2f"),
        segment=truncate(item.segment, 40),
        retries=str(item.retries),
        name_text=item.name,
        capacity_text=str(item.capacity),
        status_label=f"{item.status}".upper(),
    )


def to_throttle_audit_views(items: list[ThrottleAudit]) -> list[ThrottleAuditView]:
    views: list[ThrottleAuditView] = []
    for item in items:
        views.append(to_throttle_audit_view(item))
    return views


def sum_throttle_audit_view(view: ThrottleAuditView) -> float:
    parsed_margin = float(view.margin_text)
    parsed_retries = int(view.retries)
    parsed_capacity = int(view.capacity_text)
    return parsed_margin + float(parsed_retries) + float(parsed_capacity)


def throttle_audit_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.81
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_throttle_audit_code(code: str) -> str:
    """Puts a throttle audit code in its canonical TA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TA-"):
        return clean
    return f"TA-{clean.replace(' ', '-')}"


def classify_throttle_audit(score: float) -> str:
    """Names the band a throttle audit score falls in."""
    if score < 33.6:
        return "ok"
    if score < 73.5:
        return "critical"
    if score < 89.5:
        return "low"
    return "minimal"
