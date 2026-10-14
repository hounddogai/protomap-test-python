"""Variant overrides: the record, its stores, calculation, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.guardrail.batch.guardrail_batch import normalize_guardrail_batch_code
from acme_data.domains.experimentation.guardrail.batch.guardrail_request import GuardrailRequest
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class VariantOverrideStatus(StrEnum):
    """Where a variant override is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class VariantOverride:
    """The record of a variant override and its current status."""

    code: str
    label: str
    weight: float
    checksum: str
    batch_size: int
    model_id: str
    region: str
    approved: bool
    freshness_hours: int
    phone: str
    status: VariantOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case VariantOverrideStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: VariantOverrideStatus) -> bool:
        match self.status:
            case VariantOverrideStatus.CREATED:
                return next_ == VariantOverrideStatus.VALIDATED
            case VariantOverrideStatus.VALIDATED:
                match next_:
                    case VariantOverrideStatus.RETIRED:
                        return True
                return False
            case VariantOverrideStatus.PUBLISHED:
                match next_:
                    case VariantOverrideStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: VariantOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"variant override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'variant override'} {self.code}"

    def net_value(self) -> float:
        return round(self.weight * float(self.freshness_hours), 2)

    def copy(self) -> VariantOverride:
        return VariantOverride(
            code=self.code,
            label=self.label,
            weight=self.weight,
            checksum=self.checksum,
            batch_size=self.batch_size,
            model_id=self.model_id,
            region=self.region,
            approved=self.approved,
            freshness_hours=self.freshness_hours,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_variant_override(code: str, label: str) -> VariantOverride:
    """Starts a variant override in status created."""
    return VariantOverride(
        code=code,
        label=label,
        weight=0.0,
        checksum="",
        batch_size=0,
        model_id="",
        region="",
        approved=False,
        freshness_hours=0,
        phone="",
        status=VariantOverrideStatus.CREATED,
    )


class VariantOverrideStore(Protocol):
    """Keeps variant overrides by code."""

    def find(self, code: str) -> VariantOverride | None: ...

    def save(self, item: VariantOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[VariantOverride]: ...


@dataclass
class MemoryVariantOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, VariantOverride]
    order: list[str]

    def find(self, code: str) -> VariantOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: VariantOverride) -> None:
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

    def list(self) -> list[VariantOverride]:
        out: list[VariantOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_variant_override_store() -> VariantOverrideStore:
    return MemoryVariantOverrideStore(items={}, order=[])


@dataclass
class CachedVariantOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryVariantOverrideStore
    entries: dict[str, VariantOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> VariantOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> VariantOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: VariantOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[VariantOverride]:
        return self.inner.list()


def new_cached_variant_override_store(
    inner: MemoryVariantOverrideStore,
    ttl: int,
    clock: Clock,
) -> VariantOverrideStore:
    return CachedVariantOverrideStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class VariantOverrideQuery:
    """Selects variant overrides. Empty fields match all."""

    region: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: VariantOverride) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[VariantOverride]) -> list[VariantOverride]:
        matched: list[VariantOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_variant_overrides(store: VariantOverrideStore, query: VariantOverrideQuery) -> list[VariantOverride]:
    return query.apply(store.list())


class VariantOverrideAdjuster(Protocol):
    """One step of the variant override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: VariantOverride, value: float) -> float: ...


@dataclass
class RegionVariantOverrideAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: VariantOverride, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class VariantOverrideBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: VariantOverride, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class MinimumVariantOverrideAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: VariantOverride, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredVariantOverrideAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: VariantOverride, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapVariantOverrideAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: VariantOverride, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedVariantOverrideAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: VariantOverride, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class VariantOverrideEngine:
    """Runs the variant override steps in order and keeps a trace of each."""

    steps: list[VariantOverrideAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: VariantOverride) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[VariantOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_variant_override_engine(flags: Registry) -> VariantOverrideEngine:
    return VariantOverrideEngine(
        steps=[RegionVariantOverrideAdjuster(factors={"retail": 1.35}), VariantOverrideBatchSizeOffsetAdjuster(weight=0.92), MinimumVariantOverrideAdjuster(minimum=33.4), TieredVariantOverrideAdjuster(bounds=[1907.0, 3046.0, 6947.0, 9238.0], rates=[1.02, 0.84, 1.03, 0.87]), CapVariantOverrideAdjuster(cap=46322.0), FlaggedVariantOverrideAdjuster(flags=flags, flag="variant-override-adaptive", percent=2.1)],
        trace=[],
        floor=1.9,
        ceiling=68871.7,
    )


@dataclass
class VariantOverrideView:
    """How screens and exports show a variant override."""

    code: str
    label: str
    weight: str
    checksum: str
    batch_size: str
    model_id: str
    region: str
    approved: str
    freshness_hours: str
    phone: str
    status_label: str


def to_variant_override_view(item: VariantOverride) -> VariantOverrideView:
    return VariantOverrideView(
        code=truncate(item.code, 120),
        label=item.label,
        weight=format(item.weight, ".2f"),
        checksum=item.checksum,
        batch_size=str(item.batch_size),
        model_id=truncate(item.model_id, 64),
        region=item.region,
        approved=f"{item.approved}",
        freshness_hours=str(item.freshness_hours),
        phone=item.phone,
        status_label=f"{item.status}".upper(),
    )


def to_variant_override_views(items: list[VariantOverride]) -> list[VariantOverrideView]:
    views: list[VariantOverrideView] = []
    for item in items:
        views.append(to_variant_override_view(item))
    return views


def sum_variant_override_view(view: VariantOverrideView) -> float:
    parsed_weight = float(view.weight)
    parsed_batch_size = int(view.batch_size)
    parsed_freshness_hours = int(view.freshness_hours)
    return parsed_weight + float(parsed_batch_size) + float(parsed_freshness_hours)


@dataclass
class VariantOverrideReport:
    """Totals of variant overrides by region."""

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


def build_variant_override_report(title: str, items: list[VariantOverride], clock: Clock) -> VariantOverrideReport:
    groups: dict[str, list[VariantOverride]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[VariantOverride] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_value()), 2)
        counts[key] = len(members)
    return VariantOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_variant_override_code(code: str) -> str:
    """Puts a variant override code in its canonical VO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("VO-"):
        return clean
    return f"VO-{clean.replace(' ', '-')}"


def variant_override_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def probe_variant_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("variant-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_variant_override_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_guardrail_requests_for_override(items: list[GuardrailRequest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_variant_overrides_from_request(items: list[GuardrailRequest]) -> list[VariantOverride]:
    out: list[VariantOverride] = []
    for item in items:
        derived = new_variant_override(item.code + "-next", item.label())
        out.append(derived)
    return out


def apply_variant_override(item: VariantOverride) -> str:
    return normalize_guardrail_batch_code(item.code)
