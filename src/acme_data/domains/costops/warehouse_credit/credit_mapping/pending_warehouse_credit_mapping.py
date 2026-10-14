"""Pending warehouse credit mappings: the record, its validation rules, stores, calculation, views, reports, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.storage_tier.entry.primary_storage_tier_score import PrimaryStorageTierScore
from acme_data.domains.costops.storage_tier.entry.seasonal_storage_tier_slot import (
    seasonal_storage_tier_slot_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PendingWarehouseCreditMappingStatus(StrEnum):
    """Where a pending warehouse credit mapping is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PendingWarehouseCreditMapping:
    """One pending warehouse credit mapping, with what the planners need to act on it."""

    code: str
    name: str
    source: str
    rate: float
    external_ref: str
    discount: float
    status: PendingWarehouseCreditMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingWarehouseCreditMappingStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PendingWarehouseCreditMappingStatus) -> bool:
        match self.status:
            case PendingWarehouseCreditMappingStatus.IDLE:
                return next_ == PendingWarehouseCreditMappingStatus.STOPPED
            case PendingWarehouseCreditMappingStatus.WARMING:
                match next_:
                    case PendingWarehouseCreditMappingStatus.READY | PendingWarehouseCreditMappingStatus.DRAINING:
                        return True
                return False
            case PendingWarehouseCreditMappingStatus.READY:
                match next_:
                    case PendingWarehouseCreditMappingStatus.STOPPED:
                        return True
                return False
            case PendingWarehouseCreditMappingStatus.DRAINING:
                match next_:
                    case PendingWarehouseCreditMappingStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingWarehouseCreditMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending warehouse credit mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def net_total(self) -> float:
        return round(self.discount * self.rate, 2)

    def copy(self) -> PendingWarehouseCreditMapping:
        return PendingWarehouseCreditMapping(
            code=self.code,
            name=self.name,
            source=self.source,
            rate=self.rate,
            external_ref=self.external_ref,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_pending_warehouse_credit_mapping(code: str, name: str) -> PendingWarehouseCreditMapping:
    """Starts a pending warehouse credit mapping in status idle."""
    return PendingWarehouseCreditMapping(
        code=code,
        name=name,
        source="",
        rate=0.0,
        external_ref="",
        discount=0.0,
        status=PendingWarehouseCreditMappingStatus.IDLE,
    )


class PendingWarehouseCreditMappingRule(Protocol):
    """A rule a pending warehouse credit mapping must pass. Check returns its problems, or none."""

    def check(self, item: PendingWarehouseCreditMapping) -> list[str]: ...


@dataclass
class PendingWarehouseCreditMappingNameLengthRule:
    max_length: int

    def check(self, item: PendingWarehouseCreditMapping) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingWarehouseCreditMappingCodePrefixRule:
    prefix: str

    def check(self, item: PendingWarehouseCreditMapping) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingWarehouseCreditMappingSourceLengthRule:
    max_length: int

    def check(self, item: PendingWarehouseCreditMapping) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingWarehouseCreditMappingValidator:
    """Runs every rule of a pending warehouse credit mapping."""

    rules: list[PendingWarehouseCreditMappingRule]

    def validate(self, item: PendingWarehouseCreditMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingWarehouseCreditMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingWarehouseCreditMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_warehouse_credit_mapping_validator() -> PendingWarehouseCreditMappingValidator:
    return PendingWarehouseCreditMappingValidator(
        rules=[PendingWarehouseCreditMappingNameLengthRule(max_length=3600), PendingWarehouseCreditMappingCodePrefixRule(prefix="OPS"), PendingWarehouseCreditMappingSourceLengthRule(max_length=16)],
    )


class PendingWarehouseCreditMappingStore(Protocol):
    """Keeps pending warehouse credit mappings by code."""

    def find(self, code: str) -> PendingWarehouseCreditMapping | None: ...

    def save(self, item: PendingWarehouseCreditMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingWarehouseCreditMapping]: ...


@dataclass
class MemoryPendingWarehouseCreditMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingWarehouseCreditMapping]
    order: list[str]

    def find(self, code: str) -> PendingWarehouseCreditMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingWarehouseCreditMapping) -> None:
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

    def list(self) -> list[PendingWarehouseCreditMapping]:
        out: list[PendingWarehouseCreditMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_warehouse_credit_mapping_store() -> PendingWarehouseCreditMappingStore:
    return MemoryPendingWarehouseCreditMappingStore(items={}, order=[])


@dataclass
class CachedPendingWarehouseCreditMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingWarehouseCreditMappingStore
    entries: dict[str, PendingWarehouseCreditMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingWarehouseCreditMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingWarehouseCreditMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingWarehouseCreditMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingWarehouseCreditMapping]:
        return self.inner.list()


def new_cached_pending_warehouse_credit_mapping_store(
    inner: MemoryPendingWarehouseCreditMappingStore,
    ttl: int,
    clock: Clock,
) -> PendingWarehouseCreditMappingStore:
    return CachedPendingWarehouseCreditMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingWarehouseCreditMappingQuery:
    """Selects pending warehouse credit mappings. Empty fields match all."""

    source: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingWarehouseCreditMapping) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingWarehouseCreditMapping]) -> list[PendingWarehouseCreditMapping]:
        matched: list[PendingWarehouseCreditMapping] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_warehouse_credit_mappings(
    store: PendingWarehouseCreditMappingStore,
    query: PendingWarehouseCreditMappingQuery,
) -> list[PendingWarehouseCreditMapping]:
    return query.apply(store.list())


class PendingWarehouseCreditMappingAdjuster(Protocol):
    """One step of the pending warehouse credit mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingWarehouseCreditMapping, value: float) -> float: ...


@dataclass
class PendingWarehouseCreditMappingDiscountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus discount times {self.weight}"

    def adjust(self, item: PendingWarehouseCreditMapping, value: float) -> float:
        return value + item.discount * self.weight


@dataclass
class CapPendingWarehouseCreditMappingAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingWarehouseCreditMapping, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SourcePendingWarehouseCreditMappingAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: PendingWarehouseCreditMapping, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredPendingWarehouseCreditMappingAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingWarehouseCreditMapping, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingPendingWarehouseCreditMappingAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingWarehouseCreditMapping, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PendingWarehouseCreditMappingEngine:
    """Runs the pending warehouse credit mapping steps in order and keeps a trace of each."""

    steps: list[PendingWarehouseCreditMappingAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PendingWarehouseCreditMapping) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[PendingWarehouseCreditMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_pending_warehouse_credit_mapping_engine() -> PendingWarehouseCreditMappingEngine:
    return PendingWarehouseCreditMappingEngine(
        steps=[PendingWarehouseCreditMappingDiscountOffsetAdjuster(weight=1.74), CapPendingWarehouseCreditMappingAdjuster(cap=21994.0), SourcePendingWarehouseCreditMappingAdjuster(factors={"east": 1.03, "retail": 0.97}), TieredPendingWarehouseCreditMappingAdjuster(bounds=[3112.0, 9882.0], rates=[0.83, 0.94]), RoundingPendingWarehouseCreditMappingAdjuster(step=0.25)],
        trace=[],
        floor=2.7,
        ceiling=63626.0,
    )


@dataclass
class PendingWarehouseCreditMappingView:
    """How screens and exports show a pending warehouse credit mapping."""

    code_text: str
    name: str
    source: str
    rate: str
    external_ref_text: str
    discount: str
    status_label: str


def to_pending_warehouse_credit_mapping_view(
    item: PendingWarehouseCreditMapping,
) -> PendingWarehouseCreditMappingView:
    return PendingWarehouseCreditMappingView(
        code_text=truncate(item.code, 120),
        name=item.name,
        source=item.source,
        rate=format(item.rate, ".2f"),
        external_ref_text=item.external_ref,
        discount=format(item.discount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_pending_warehouse_credit_mapping_views(
    items: list[PendingWarehouseCreditMapping],
) -> list[PendingWarehouseCreditMappingView]:
    views: list[PendingWarehouseCreditMappingView] = []
    for item in items:
        views.append(to_pending_warehouse_credit_mapping_view(item))
    return views


def sum_pending_warehouse_credit_mapping_view(view: PendingWarehouseCreditMappingView) -> float:
    parsed_rate = float(view.rate)
    parsed_discount = float(view.discount)
    return parsed_rate + parsed_discount


@dataclass
class PendingWarehouseCreditMappingReport:
    """Totals of pending warehouse credit mappings by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_pending_warehouse_credit_mapping_report(
    title: str,
    items: list[PendingWarehouseCreditMapping],
    clock: Clock,
) -> PendingWarehouseCreditMappingReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return PendingWarehouseCreditMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_pending_warehouse_credit_mapping_code(code: str) -> str:
    """Puts a pending warehouse credit mapping code in its canonical PWCM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PWCM-"):
        return clean
    return f"PWCM-{clean.replace(' ', '-')}"


def merge_pending_warehouse_credit_mapping_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_pending_warehouse_credit_mapping() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-warehouse-credit-mapping")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_primary_storage_tier_scores_for_mapping(items: list[PrimaryStorageTierScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_pending_warehouse_credit_mappings_from_score(
    items: list[PrimaryStorageTierScore],
) -> list[PendingWarehouseCreditMapping]:
    out: list[PendingWarehouseCreditMapping] = []
    for item in items:
        derived = new_pending_warehouse_credit_mapping(item.code + "-next", item.label())
        out.append(derived)
    return out


def normalize_pending_warehouse_credit_mapping(item: PendingWarehouseCreditMapping) -> str:
    return seasonal_storage_tier_slot_bucket(item.net_total())
