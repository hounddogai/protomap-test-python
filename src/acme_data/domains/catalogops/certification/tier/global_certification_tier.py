"""Global certification tiers: the record, its stores, calculation, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.tag_policy.baseline.tag_policy_baseline import TagPolicyBaseline
from acme_data.domains.catalogops.tag_policy.baseline.tag_policy_checkpoint import tag_policy_checkpoint_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalCertificationTierStatus(StrEnum):
    """Where a global certification tier is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class GlobalCertificationTier:
    """The record of a global certification tier and its current status."""

    code: str
    label: str
    limit: int
    amount: float
    attributes: dict[str, str]
    currency: str
    job_id: str
    name: str
    updated_at: int
    starts_at: int
    notes: str
    status: GlobalCertificationTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalCertificationTierStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: GlobalCertificationTierStatus) -> bool:
        match self.status:
            case GlobalCertificationTierStatus.OPEN:
                match next_:
                    case GlobalCertificationTierStatus.RESOLVED | GlobalCertificationTierStatus.ARCHIVED:
                        return True
                return False
            case GlobalCertificationTierStatus.IN_REVIEW:
                match next_:
                    case GlobalCertificationTierStatus.RESOLVED:
                        return True
                return False
            case GlobalCertificationTierStatus.RESOLVED:
                match next_:
                    case GlobalCertificationTierStatus.REOPENED | GlobalCertificationTierStatus.ARCHIVED:
                        return True
                return False
            case GlobalCertificationTierStatus.REOPENED:
                match next_:
                    case GlobalCertificationTierStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalCertificationTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global certification tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_exposure(self) -> float:
        return round(float(self.updated_at) * float(self.starts_at), 2)

    def copy(self) -> GlobalCertificationTier:
        return GlobalCertificationTier(
            code=self.code,
            label=self.label,
            limit=self.limit,
            amount=self.amount,
            attributes=self.attributes,
            currency=self.currency,
            job_id=self.job_id,
            name=self.name,
            updated_at=self.updated_at,
            starts_at=self.starts_at,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_global_certification_tier(code: str, label: str) -> GlobalCertificationTier:
    """Starts a global certification tier in status open."""
    return GlobalCertificationTier(
        code=code,
        label=label,
        limit=0,
        amount=0.0,
        attributes={},
        currency="",
        job_id="",
        name="",
        updated_at=0,
        starts_at=0,
        notes="",
        status=GlobalCertificationTierStatus.OPEN,
    )


class GlobalCertificationTierStore(Protocol):
    """Keeps global certification tiers by code."""

    def find(self, code: str) -> GlobalCertificationTier | None: ...

    def save(self, item: GlobalCertificationTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalCertificationTier]: ...


@dataclass
class MemoryGlobalCertificationTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalCertificationTier]
    order: list[str]

    def find(self, code: str) -> GlobalCertificationTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalCertificationTier) -> None:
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

    def list(self) -> list[GlobalCertificationTier]:
        out: list[GlobalCertificationTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_certification_tier_store() -> GlobalCertificationTierStore:
    return MemoryGlobalCertificationTierStore(items={}, order=[])


@dataclass
class CachedGlobalCertificationTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalCertificationTierStore
    entries: dict[str, GlobalCertificationTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalCertificationTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalCertificationTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalCertificationTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalCertificationTier]:
        return self.inner.list()


def new_cached_global_certification_tier_store(
    inner: MemoryGlobalCertificationTierStore,
    ttl: int,
    clock: Clock,
) -> GlobalCertificationTierStore:
    return CachedGlobalCertificationTierStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalCertificationTierQuery:
    """Selects global certification tiers. Empty fields match all."""

    label: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalCertificationTier) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalCertificationTier]) -> list[GlobalCertificationTier]:
        matched: list[GlobalCertificationTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_certification_tiers(
    store: GlobalCertificationTierStore,
    query: GlobalCertificationTierQuery,
) -> list[GlobalCertificationTier]:
    return query.apply(store.list())


class GlobalCertificationTierModifier(Protocol):
    """One step of the global certification tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalCertificationTier, value: float) -> float: ...


@dataclass
class TieredGlobalCertificationTierAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalCertificationTier, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingGlobalCertificationTierAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalCertificationTier, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class GlobalCertificationTierUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: GlobalCertificationTier, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class GlobalCertificationTierEngine:
    """Runs the global certification tier steps in order and keeps a trace of each."""

    steps: list[GlobalCertificationTierModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GlobalCertificationTier) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalCertificationTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_global_certification_tier_engine() -> GlobalCertificationTierEngine:
    return GlobalCertificationTierEngine(
        steps=[TieredGlobalCertificationTierAdjuster(bounds=[4315.0, 9476.0], rates=[1.19, 1.12]), RoundingGlobalCertificationTierAdjuster(step=0.1), GlobalCertificationTierUpdatedAtOffsetAdjuster(weight=0.96)],
        trace=[],
        floor=1.8,
        ceiling=82869.1,
    )


@dataclass
class GlobalCertificationTierReport:
    """Totals of global certification tiers by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_global_certification_tier_report(
    title: str,
    items: list[GlobalCertificationTier],
    clock: Clock,
) -> GlobalCertificationTierReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_exposure()
        counts[key] = counts.get(key, 0) + 1
    return GlobalCertificationTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_global_certification_tier_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_global_certification_tier_code(code: str) -> str:
    """Puts a global certification tier code in its canonical GCT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GCT-"):
        return clean
    return f"GCT-{clean.replace(' ', '-')}"


def summarize_tag_policy_baselines_for_tier(items: list[TagPolicyBaseline]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_global_certification_tiers_from_baseline(
    items: list[TagPolicyBaseline],
) -> list[GlobalCertificationTier]:
    out: list[GlobalCertificationTier] = []
    for item in items:
        derived = new_global_certification_tier(item.code + "-copy", item.label())
        out.append(derived)
    return out


def resolve_global_certification_tier(item: GlobalCertificationTier) -> float:
    return tag_policy_checkpoint_weight(2, True)
