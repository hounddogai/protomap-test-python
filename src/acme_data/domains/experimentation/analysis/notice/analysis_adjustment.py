"""Analysis adjustments: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AnalysisAdjustmentStatus(StrEnum):
    """Where a analysis adjustment is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class AnalysisAdjustment:
    """The record of a analysis adjustment and its current status."""

    code: str
    name: str
    margin: float
    discount: float
    ceiling: float
    visible: bool
    limit: int
    region: str
    starts_at: int
    timezone: str
    status: AnalysisAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AnalysisAdjustmentStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: AnalysisAdjustmentStatus) -> bool:
        match self.status:
            case AnalysisAdjustmentStatus.IDLE:
                match next_:
                    case AnalysisAdjustmentStatus.READY:
                        return True
                return False
            case AnalysisAdjustmentStatus.WARMING:
                match next_:
                    case AnalysisAdjustmentStatus.DRAINING:
                        return True
                return False
            case AnalysisAdjustmentStatus.READY:
                match next_:
                    case AnalysisAdjustmentStatus.STOPPED:
                        return True
                return False
            case AnalysisAdjustmentStatus.DRAINING:
                match next_:
                    case AnalysisAdjustmentStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: AnalysisAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"analysis adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def projected_load(self) -> float:
        return round(self.discount * float(self.limit), 2)

    def copy(self) -> AnalysisAdjustment:
        return AnalysisAdjustment(
            code=self.code,
            name=self.name,
            margin=self.margin,
            discount=self.discount,
            ceiling=self.ceiling,
            visible=self.visible,
            limit=self.limit,
            region=self.region,
            starts_at=self.starts_at,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_analysis_adjustment(code: str, name: str) -> AnalysisAdjustment:
    """Starts a analysis adjustment in status idle."""
    return AnalysisAdjustment(
        code=code,
        name=name,
        margin=0.0,
        discount=0.0,
        ceiling=0.0,
        visible=False,
        limit=0,
        region="",
        starts_at=0,
        timezone="",
        status=AnalysisAdjustmentStatus.IDLE,
    )


class AnalysisAdjustmentRule(Protocol):
    """A rule a analysis adjustment must pass. Check returns its problems, or none."""

    def check(self, item: AnalysisAdjustment) -> list[str]: ...


@dataclass
class AnalysisAdjustmentAllowedNameRule:
    allowed: list[str]

    def check(self, item: AnalysisAdjustment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is not allowed"]
        return []


@dataclass
class AnalysisAdjustmentCodePrefixRule:
    prefix: str

    def check(self, item: AnalysisAdjustment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AnalysisAdjustmentRequiredTimezoneRule:
    message: str

    def check(self, item: AnalysisAdjustment) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class AnalysisAdjustmentRequiredCodeRule:
    message: str

    def check(self, item: AnalysisAdjustment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AnalysisAdjustmentRegionLengthRule:
    max_length: int

    def check(self, item: AnalysisAdjustment) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AnalysisAdjustmentNameLengthRule:
    max_length: int

    def check(self, item: AnalysisAdjustment) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AnalysisAdjustmentValidator:
    """Runs every rule of a analysis adjustment."""

    rules: list[AnalysisAdjustmentRule]

    def validate(self, item: AnalysisAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AnalysisAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AnalysisAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_analysis_adjustment_validator() -> AnalysisAdjustmentValidator:
    return AnalysisAdjustmentValidator(
        rules=[AnalysisAdjustmentAllowedNameRule(allowed=["capped"]), AnalysisAdjustmentCodePrefixRule(prefix="OPS"), AnalysisAdjustmentRequiredTimezoneRule(message="analysis adjustment needs an entry"), AnalysisAdjustmentRequiredCodeRule(message="analysis adjustment needs this field"), AnalysisAdjustmentRegionLengthRule(max_length=1000), AnalysisAdjustmentNameLengthRule(max_length=32)],
    )


class AnalysisAdjustmentStore(Protocol):
    """Keeps analysis adjustments by code."""

    def find(self, code: str) -> AnalysisAdjustment | None: ...

    def save(self, item: AnalysisAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AnalysisAdjustment]: ...


@dataclass
class MemoryAnalysisAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AnalysisAdjustment]
    order: list[str]

    def find(self, code: str) -> AnalysisAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AnalysisAdjustment) -> None:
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

    def list(self) -> list[AnalysisAdjustment]:
        out: list[AnalysisAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_analysis_adjustment_store() -> AnalysisAdjustmentStore:
    return MemoryAnalysisAdjustmentStore(items={}, order=[])


@dataclass
class CachedAnalysisAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAnalysisAdjustmentStore
    entries: dict[str, AnalysisAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AnalysisAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AnalysisAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AnalysisAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AnalysisAdjustment]:
        return self.inner.list()


def new_cached_analysis_adjustment_store(
    inner: MemoryAnalysisAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> AnalysisAdjustmentStore:
    return CachedAnalysisAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AnalysisAdjustmentQuery:
    """Selects analysis adjustments. Empty fields match all."""

    region: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: AnalysisAdjustment) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AnalysisAdjustment]) -> list[AnalysisAdjustment]:
        matched: list[AnalysisAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_analysis_adjustments(
    store: AnalysisAdjustmentStore,
    query: AnalysisAdjustmentQuery,
) -> list[AnalysisAdjustment]:
    return query.apply(store.list())


class AnalysisAdjustmentModifier(Protocol):
    """One step of the analysis adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AnalysisAdjustment, value: float) -> float: ...


@dataclass
class TieredAnalysisAdjustmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AnalysisAdjustment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedAnalysisAdjustmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AnalysisAdjustment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumAnalysisAdjustmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AnalysisAdjustment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RegionAnalysisAdjustmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: AnalysisAdjustment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class AnalysisAdjustmentDiscountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus discount times {self.weight}"

    def adjust(self, item: AnalysisAdjustment, value: float) -> float:
        return value + item.discount * self.weight


@dataclass
class AnalysisAdjustmentEngine:
    """Runs the analysis adjustment steps in order and keeps a trace of each."""

    steps: list[AnalysisAdjustmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: AnalysisAdjustment) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AnalysisAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_analysis_adjustment_engine(flags: Registry) -> AnalysisAdjustmentEngine:
    return AnalysisAdjustmentEngine(
        steps=[TieredAnalysisAdjustmentAdjuster(bounds=[1947.0, 5662.0, 9255.0], rates=[0.99, 1.04, 0.81]), FlaggedAnalysisAdjustmentAdjuster(flags=flags, flag="analysis-adjustment-strict", percent=1.7), MinimumAnalysisAdjustmentAdjuster(minimum=17.1), RegionAnalysisAdjustmentAdjuster(factors={"east": 1.07, "west": 0.77}), AnalysisAdjustmentDiscountOffsetAdjuster(weight=1.68)],
        trace=[],
        floor=3.0,
        ceiling=48124.8,
    )


@dataclass
class AnalysisAdjustmentReport:
    """Totals of analysis adjustments by region."""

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


def build_analysis_adjustment_report(
    title: str,
    items: list[AnalysisAdjustment],
    clock: Clock,
) -> AnalysisAdjustmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return AnalysisAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def analysis_adjustment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def merge_analysis_adjustment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_analysis_adjustment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("analysis-adjustment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_analysis_adjustment(score: float) -> str:
    """Names the band a analysis adjustment score falls in."""
    if score < 6.8:
        return "ok"
    if score < 29.9:
        return "elevated"
    if score < 56.3:
        return "watch"
    return "medium"
