"""Warehouse credit overrides: the record, its validation rules, stores, calculation, views, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.warehouse_credit.baseline.lenient_warehouse_credit_metric import (
    lenient_warehouse_credit_metric_bucket,
)
from acme_data.domains.costops.warehouse_credit.baseline.warehouse_credit_forecast import WarehouseCreditForecast
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class WarehouseCreditOverrideStatus(StrEnum):
    """Where a warehouse credit override is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class WarehouseCreditOverride:
    """A warehouse credit override as the warehouse credit team keeps it."""

    code: str
    name: str
    pinned: bool
    partition: str
    ratio: float
    schema_version: int
    checksum: str
    status: WarehouseCreditOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WarehouseCreditOverrideStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: WarehouseCreditOverrideStatus) -> bool:
        match self.status:
            case WarehouseCreditOverrideStatus.REQUESTED:
                return next_ == WarehouseCreditOverrideStatus.REVOKED or next_ == WarehouseCreditOverrideStatus.EXPIRED
            case WarehouseCreditOverrideStatus.GRANTED:
                return next_ == WarehouseCreditOverrideStatus.EXPIRED
            case WarehouseCreditOverrideStatus.REVOKED:
                return next_ == WarehouseCreditOverrideStatus.EXPIRED
        return False

    def move_to(self, next_: WarehouseCreditOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"warehouse credit override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'warehouse credit override'} {self.code}"

    def net_exposure(self) -> float:
        return round(float(self.schema_version) - self.ratio, 2)

    def copy(self) -> WarehouseCreditOverride:
        return WarehouseCreditOverride(
            code=self.code,
            name=self.name,
            pinned=self.pinned,
            partition=self.partition,
            ratio=self.ratio,
            schema_version=self.schema_version,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_warehouse_credit_override(code: str, name: str) -> WarehouseCreditOverride:
    """Starts a warehouse credit override in status requested."""
    return WarehouseCreditOverride(
        code=code,
        name=name,
        pinned=False,
        partition="",
        ratio=0.0,
        schema_version=0,
        checksum="",
        status=WarehouseCreditOverrideStatus.REQUESTED,
    )


class WarehouseCreditOverrideRule(Protocol):
    """A rule a warehouse credit override must pass. Check returns its problems, or none."""

    def check(self, item: WarehouseCreditOverride) -> list[str]: ...


@dataclass
class WarehouseCreditOverridePartitionLengthRule:
    max_length: int

    def check(self, item: WarehouseCreditOverride) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WarehouseCreditOverrideRequiredCodeRule:
    message: str

    def check(self, item: WarehouseCreditOverride) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WarehouseCreditOverrideRatioRangeRule:
    min: float
    max: float

    def check(self, item: WarehouseCreditOverride) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class WarehouseCreditOverrideSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: WarehouseCreditOverride) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class WarehouseCreditOverrideRequiredChecksumRule:
    message: str

    def check(self, item: WarehouseCreditOverride) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class WarehouseCreditOverrideValidator:
    """Runs every rule of a warehouse credit override."""

    rules: list[WarehouseCreditOverrideRule]

    def validate(self, item: WarehouseCreditOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WarehouseCreditOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WarehouseCreditOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_warehouse_credit_override_validator() -> WarehouseCreditOverrideValidator:
    return WarehouseCreditOverrideValidator(
        rules=[WarehouseCreditOverridePartitionLengthRule(max_length=120), WarehouseCreditOverrideRequiredCodeRule(message="warehouse credit override needs a value"), WarehouseCreditOverrideRatioRangeRule(min=8.1, max=3584.0), WarehouseCreditOverrideSchemaVersionRangeRule(min=32, max=64), WarehouseCreditOverrideRequiredChecksumRule(message="warehouse credit override needs a value")],
    )


class WarehouseCreditOverrideStore(Protocol):
    """Keeps warehouse credit overrides by code."""

    def find(self, code: str) -> WarehouseCreditOverride | None: ...

    def save(self, item: WarehouseCreditOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WarehouseCreditOverride]: ...


@dataclass
class MemoryWarehouseCreditOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WarehouseCreditOverride]
    order: list[str]

    def find(self, code: str) -> WarehouseCreditOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WarehouseCreditOverride) -> None:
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

    def list(self) -> list[WarehouseCreditOverride]:
        out: list[WarehouseCreditOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_warehouse_credit_override_store() -> WarehouseCreditOverrideStore:
    return MemoryWarehouseCreditOverrideStore(items={}, order=[])


@dataclass
class CachedWarehouseCreditOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWarehouseCreditOverrideStore
    entries: dict[str, WarehouseCreditOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WarehouseCreditOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WarehouseCreditOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WarehouseCreditOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WarehouseCreditOverride]:
        return self.inner.list()


def new_cached_warehouse_credit_override_store(
    inner: MemoryWarehouseCreditOverrideStore,
    ttl: int,
    clock: Clock,
) -> WarehouseCreditOverrideStore:
    return CachedWarehouseCreditOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WarehouseCreditOverrideQuery:
    """Selects warehouse credit overrides. Empty fields match all."""

    name: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: WarehouseCreditOverride) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WarehouseCreditOverride]) -> list[WarehouseCreditOverride]:
        matched: list[WarehouseCreditOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_warehouse_credit_overrides(
    store: WarehouseCreditOverrideStore,
    query: WarehouseCreditOverrideQuery,
) -> list[WarehouseCreditOverride]:
    return query.apply(store.list())


class WarehouseCreditOverrideAdjuster(Protocol):
    """One step of the warehouse credit override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WarehouseCreditOverride, value: float) -> float: ...


@dataclass
class WarehouseCreditOverrideRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ratio times {self.weight}"

    def adjust(self, item: WarehouseCreditOverride, value: float) -> float:
        return value + item.ratio * self.weight


@dataclass
class FlaggedWarehouseCreditOverrideAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WarehouseCreditOverride, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentWarehouseCreditOverrideAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WarehouseCreditOverride, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumWarehouseCreditOverrideAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WarehouseCreditOverride, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class WarehouseCreditOverrideEngine:
    """Runs the warehouse credit override steps in order and keeps a trace of each."""

    steps: list[WarehouseCreditOverrideAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: WarehouseCreditOverride) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WarehouseCreditOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_warehouse_credit_override_engine(flags: Registry) -> WarehouseCreditOverrideEngine:
    return WarehouseCreditOverrideEngine(
        steps=[WarehouseCreditOverrideRatioOffsetAdjuster(weight=0.77), FlaggedWarehouseCreditOverrideAdjuster(flags=flags, flag="warehouse-credit-override-scheduled", percent=-7.4), PercentWarehouseCreditOverrideAdjuster(percent=13.2), MinimumWarehouseCreditOverrideAdjuster(minimum=2.1)],
        trace=[],
        floor=0.2,
        ceiling=87880.5,
    )


@dataclass
class WarehouseCreditOverrideView:
    """How screens and exports show a warehouse credit override."""

    code_text: str
    name_text: str
    pinned: str
    partition: str
    ratio: str
    schema_version: str
    checksum: str
    status_label: str


def to_warehouse_credit_override_view(item: WarehouseCreditOverride) -> WarehouseCreditOverrideView:
    return WarehouseCreditOverrideView(
        code_text=item.code,
        name_text=item.name,
        pinned=f"{item.pinned}",
        partition=item.partition,
        ratio=format(item.ratio, ".2f"),
        schema_version=str(item.schema_version),
        checksum=item.checksum,
        status_label=f"{item.status}".upper(),
    )


def to_warehouse_credit_override_views(items: list[WarehouseCreditOverride]) -> list[WarehouseCreditOverrideView]:
    views: list[WarehouseCreditOverrideView] = []
    for item in items:
        views.append(to_warehouse_credit_override_view(item))
    return views


def sum_warehouse_credit_override_view(view: WarehouseCreditOverrideView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_schema_version = int(view.schema_version)
    return parsed_ratio + float(parsed_schema_version)


def normalize_warehouse_credit_override_code(code: str) -> str:
    """Puts a warehouse credit override code in its canonical WCO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WCO-"):
        return clean
    return f"WCO-{clean.replace(' ', '-')}"


def warehouse_credit_override_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def merge_warehouse_credit_override_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_warehouse_credit_forecasts_for_override(items: list[WarehouseCreditForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_warehouse_credit_overrides_from_forecast(
    items: list[WarehouseCreditForecast],
) -> list[WarehouseCreditOverride]:
    out: list[WarehouseCreditOverride] = []
    for item in items:
        derived = new_warehouse_credit_override(item.code + "-copy", item.label())
        out.append(derived)
    return out


def classify_warehouse_credit_override(item: WarehouseCreditOverride) -> str:
    return lenient_warehouse_credit_metric_bucket(item.net_exposure())
