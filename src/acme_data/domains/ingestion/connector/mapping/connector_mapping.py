"""Connector mappings: the record, its validation rules, stores, calculation, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.connector.rollup.connector_assignment import normalize_connector_assignment_code
from acme_data.domains.ingestion.connector.rollup.connector_segment import ConnectorSegment
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ConnectorMappingStatus(StrEnum):
    """Where a connector mapping is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ConnectorMapping:
    """One connector mapping, with what the planners need to act on it."""

    code: str
    label: str
    quantity: int
    threshold: float
    country: str
    retries: int
    floor_value: float
    pinned: bool
    reviewer: str
    status: ConnectorMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConnectorMappingStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ConnectorMappingStatus) -> bool:
        match self.status:
            case ConnectorMappingStatus.IDLE:
                match next_:
                    case ConnectorMappingStatus.WARMING:
                        return True
                return False
            case ConnectorMappingStatus.WARMING:
                return next_ == ConnectorMappingStatus.DRAINING
            case ConnectorMappingStatus.READY:
                return next_ == ConnectorMappingStatus.DRAINING or next_ == ConnectorMappingStatus.STOPPED
            case ConnectorMappingStatus.DRAINING:
                match next_:
                    case ConnectorMappingStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ConnectorMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"connector mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'connector mapping'} {self.code}"

    def adjusted_total(self) -> float:
        return round(float(self.retries) + self.threshold, 2)

    def copy(self) -> ConnectorMapping:
        return ConnectorMapping(
            code=self.code,
            label=self.label,
            quantity=self.quantity,
            threshold=self.threshold,
            country=self.country,
            retries=self.retries,
            floor_value=self.floor_value,
            pinned=self.pinned,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_connector_mapping(code: str, label: str) -> ConnectorMapping:
    """Starts a connector mapping in status idle."""
    return ConnectorMapping(
        code=code,
        label=label,
        quantity=0,
        threshold=0.0,
        country="",
        retries=0,
        floor_value=0.0,
        pinned=False,
        reviewer="",
        status=ConnectorMappingStatus.IDLE,
    )


class ConnectorMappingRule(Protocol):
    """A rule a connector mapping must pass. Check returns its problems, or none."""

    def check(self, item: ConnectorMapping) -> list[str]: ...


@dataclass
class ConnectorMappingFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: ConnectorMapping) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class ConnectorMappingAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ConnectorMapping) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class ConnectorMappingRequiredLabelRule:
    message: str

    def check(self, item: ConnectorMapping) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ConnectorMappingValidator:
    """Runs every rule of a connector mapping."""

    rules: list[ConnectorMappingRule]

    def validate(self, item: ConnectorMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ConnectorMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConnectorMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_connector_mapping_validator() -> ConnectorMappingValidator:
    return ConnectorMappingValidator(
        rules=[ConnectorMappingFloorValueRangeRule(min=9.9, max=424.9), ConnectorMappingAllowedCodeRule(allowed=["batched"]), ConnectorMappingRequiredLabelRule(message="connector mapping needs an entry")],
    )


class ConnectorMappingStore(Protocol):
    """Keeps connector mappings by code."""

    def find(self, code: str) -> ConnectorMapping | None: ...

    def save(self, item: ConnectorMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConnectorMapping]: ...


@dataclass
class MemoryConnectorMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConnectorMapping]
    order: list[str]

    def find(self, code: str) -> ConnectorMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConnectorMapping) -> None:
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

    def list(self) -> list[ConnectorMapping]:
        out: list[ConnectorMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_connector_mapping_store() -> ConnectorMappingStore:
    return MemoryConnectorMappingStore(items={}, order=[])


@dataclass
class CachedConnectorMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConnectorMappingStore
    entries: dict[str, ConnectorMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConnectorMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConnectorMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConnectorMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConnectorMapping]:
        return self.inner.list()


def new_cached_connector_mapping_store(
    inner: MemoryConnectorMappingStore,
    ttl: int,
    clock: Clock,
) -> ConnectorMappingStore:
    return CachedConnectorMappingStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConnectorMappingQuery:
    """Selects connector mappings. Empty fields match all."""

    country: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConnectorMapping) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConnectorMapping]) -> list[ConnectorMapping]:
        matched: list[ConnectorMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_connector_mappings(store: ConnectorMappingStore, query: ConnectorMappingQuery) -> list[ConnectorMapping]:
    return query.apply(store.list())


class ConnectorMappingAdjuster(Protocol):
    """One step of the connector mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConnectorMapping, value: float) -> float: ...


@dataclass
class MinimumConnectorMappingAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ConnectorMapping, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingConnectorMappingAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ConnectorMapping, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredConnectorMappingAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ConnectorMapping, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CountryConnectorMappingAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: ConnectorMapping, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapConnectorMappingAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ConnectorMapping, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ConnectorMappingEngine:
    """Runs the connector mapping steps in order and keeps a trace of each."""

    steps: list[ConnectorMappingAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ConnectorMapping) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[ConnectorMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_connector_mapping_engine() -> ConnectorMappingEngine:
    return ConnectorMappingEngine(
        steps=[MinimumConnectorMappingAdjuster(minimum=1.1), RoundingConnectorMappingAdjuster(step=0.1), TieredConnectorMappingAdjuster(bounds=[5589.0, 6521.0, 8066.0, 8636.0], rates=[0.95, 0.83, 0.89, 1.18]), CountryConnectorMappingAdjuster(factors={"online": 1.14, "retail": 0.89, "west": 0.93}), CapConnectorMappingAdjuster(cap=24670.0)],
        trace=[],
        floor=3.6,
        ceiling=43124.9,
    )


@dataclass
class ConnectorMappingReport:
    """Totals of connector mappings by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_connector_mapping_report(
    title: str,
    items: list[ConnectorMapping],
    clock: Clock,
) -> ConnectorMappingReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return ConnectorMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_connector_mapping() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("connector-mapping")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def connector_mapping_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.12
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_connector_mapping(score: float) -> str:
    """Names the band a connector mapping score falls in."""
    if score < 26.0:
        return "elevated"
    if score < 86.9:
        return "high"
    if score < 86.9:
        return "low"
    return "medium"


def merge_connector_mapping_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_connector_segments_for_mapping(items: list[ConnectorSegment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_connector_mappings_from_segment(items: list[ConnectorSegment]) -> list[ConnectorMapping]:
    out: list[ConnectorMapping] = []
    for item in items:
        derived = new_connector_mapping(item.code + "-next", item.label())
        out.append(derived)
    return out


def apply_connector_mapping(item: ConnectorMapping) -> str:
    return normalize_connector_assignment_code(item.code)
