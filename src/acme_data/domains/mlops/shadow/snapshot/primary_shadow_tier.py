"""Primary shadow tiers: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.feature_view.checkpoint.feature_view_group import feature_view_group_weight
from acme_data.domains.mlops.feature_view.checkpoint.scheduled_feature_view_snapshot import (
    ScheduledFeatureViewSnapshot,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.text import normalize, truncate


class PrimaryShadowTierStatus(StrEnum):
    """Where a primary shadow tier is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PrimaryShadowTier:
    """The record of a primary shadow tier and its current status."""

    code: str
    name: str
    source: str
    archived: bool
    owner_id: str
    amount: float
    status: PrimaryShadowTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryShadowTierStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PrimaryShadowTierStatus) -> bool:
        match self.status:
            case PrimaryShadowTierStatus.PROPOSED:
                match next_:
                    case PrimaryShadowTierStatus.APPROVED | PrimaryShadowTierStatus.REJECTED:
                        return True
                return False
            case PrimaryShadowTierStatus.APPROVED:
                return next_ == PrimaryShadowTierStatus.REJECTED
            case PrimaryShadowTierStatus.REJECTED:
                return next_ == PrimaryShadowTierStatus.WITHDRAWN
        return False

    def move_to(self, next_: PrimaryShadowTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary shadow tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> PrimaryShadowTier:
        return PrimaryShadowTier(
            code=self.code,
            name=self.name,
            source=self.source,
            archived=self.archived,
            owner_id=self.owner_id,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_primary_shadow_tier(code: str, name: str) -> PrimaryShadowTier:
    """Starts a primary shadow tier in status proposed."""
    return PrimaryShadowTier(
        code=code,
        name=name,
        source="",
        archived=False,
        owner_id="",
        amount=0.0,
        status=PrimaryShadowTierStatus.PROPOSED,
    )


class PrimaryShadowTierRule(Protocol):
    """A rule a primary shadow tier must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryShadowTier) -> list[str]: ...


@dataclass
class PrimaryShadowTierSourceLengthRule:
    max_length: int

    def check(self, item: PrimaryShadowTier) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryShadowTierRequiredNameRule:
    message: str

    def check(self, item: PrimaryShadowTier) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryShadowTierAllowedOwnerIdRule:
    allowed: list[str]

    def check(self, item: PrimaryShadowTier) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_id) in self.allowed:
            return [f"owner id {item.owner_id} is missing"]
        return []


@dataclass
class PrimaryShadowTierCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryShadowTier) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryShadowTierRequiredOwnerIdRule:
    message: str

    def check(self, item: PrimaryShadowTier) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryShadowTierValidator:
    """Runs every rule of a primary shadow tier."""

    rules: list[PrimaryShadowTierRule]

    def validate(self, item: PrimaryShadowTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryShadowTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryShadowTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_shadow_tier_validator() -> PrimaryShadowTierValidator:
    return PrimaryShadowTierValidator(
        rules=[PrimaryShadowTierSourceLengthRule(max_length=16), PrimaryShadowTierRequiredNameRule(message="primary shadow tier needs a value"), PrimaryShadowTierAllowedOwnerIdRule(allowed=["manual", "seasonal"]), PrimaryShadowTierCodeLengthRule(max_length=3600), PrimaryShadowTierRequiredOwnerIdRule(message="primary shadow tier needs this field")],
    )


class PrimaryShadowTierStore(Protocol):
    """Keeps primary shadow tiers by code."""

    def find(self, code: str) -> PrimaryShadowTier | None: ...

    def save(self, item: PrimaryShadowTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryShadowTier]: ...


@dataclass
class MemoryPrimaryShadowTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryShadowTier]
    order: list[str]

    def find(self, code: str) -> PrimaryShadowTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryShadowTier) -> None:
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

    def list(self) -> list[PrimaryShadowTier]:
        out: list[PrimaryShadowTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_shadow_tier_store() -> PrimaryShadowTierStore:
    return MemoryPrimaryShadowTierStore(items={}, order=[])


@dataclass
class CachedPrimaryShadowTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryShadowTierStore
    entries: dict[str, PrimaryShadowTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryShadowTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryShadowTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryShadowTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryShadowTier]:
        return self.inner.list()


def new_cached_primary_shadow_tier_store(
    inner: MemoryPrimaryShadowTierStore,
    ttl: int,
    clock: Clock,
) -> PrimaryShadowTierStore:
    return CachedPrimaryShadowTierStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class PrimaryShadowTierQuery:
    """Selects primary shadow tiers. Empty fields match all."""

    source: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryShadowTier) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryShadowTier]) -> list[PrimaryShadowTier]:
        matched: list[PrimaryShadowTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_shadow_tiers(
    store: PrimaryShadowTierStore,
    query: PrimaryShadowTierQuery,
) -> list[PrimaryShadowTier]:
    return query.apply(store.list())


class PrimaryShadowTierFactor(Protocol):
    """One step of the primary shadow tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryShadowTier, value: float) -> float: ...


@dataclass
class FlaggedPrimaryShadowTierAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryShadowTier, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PrimaryShadowTierAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: PrimaryShadowTier, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class TieredPrimaryShadowTierAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryShadowTier, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SourcePrimaryShadowTierAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: PrimaryShadowTier, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PrimaryShadowTierEngine:
    """Runs the primary shadow tier steps in order and keeps a trace of each."""

    steps: list[PrimaryShadowTierFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PrimaryShadowTier) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[PrimaryShadowTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_primary_shadow_tier_engine(flags: Registry) -> PrimaryShadowTierEngine:
    return PrimaryShadowTierEngine(
        steps=[FlaggedPrimaryShadowTierAdjuster(flags=flags, flag="primary-shadow-tier-capped", percent=6.2), PrimaryShadowTierAmountOffsetAdjuster(weight=1.3), TieredPrimaryShadowTierAdjuster(bounds=[2850.0, 3070.0, 4250.0, 6899.0], rates=[1.2, 0.88, 1.08, 0.97]), SourcePrimaryShadowTierAdjuster(factors={"retail": 1.0})],
        trace=[],
        floor=3.5,
        ceiling=47731.8,
    )


@dataclass
class PrimaryShadowTierView:
    """How screens and exports show a primary shadow tier."""

    code_text: str
    name: str
    source: str
    archived: str
    owner_id: str
    amount: str
    status_label: str


def to_primary_shadow_tier_view(item: PrimaryShadowTier) -> PrimaryShadowTierView:
    return PrimaryShadowTierView(
        code_text=item.code,
        name=item.name,
        source=truncate(item.source, 80),
        archived=f"{item.archived}",
        owner_id=item.owner_id,
        amount=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_primary_shadow_tier_views(items: list[PrimaryShadowTier]) -> list[PrimaryShadowTierView]:
    views: list[PrimaryShadowTierView] = []
    for item in items:
        views.append(to_primary_shadow_tier_view(item))
    return views


def sum_primary_shadow_tier_view(view: PrimaryShadowTierView) -> float:
    parsed_amount = float(view.amount)
    return parsed_amount


@dataclass
class PrimaryShadowTierCoordinator:
    """Moves primary shadow tiers through their life cycle and keeps a journal of what it did."""

    store: PrimaryShadowTierStore
    validator: PrimaryShadowTierValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryShadowTierEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary shadow tier {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryShadowTierStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary shadow tier {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryShadowTierStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary shadow tier {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_primary_shadow_tier_coordinator(
    store: PrimaryShadowTierStore,
    clock: Clock,
    flags: Registry,
) -> PrimaryShadowTierCoordinator:
    return PrimaryShadowTierCoordinator(
        store=store,
        validator=default_primary_shadow_tier_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_shadow_tier_engine(flags),
    )


def primary_shadow_tier_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 42975.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 42975.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_primary_shadow_tier_code(code: str) -> str:
    """Puts a primary shadow tier code in its canonical PST- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PST-"):
        return clean
    return f"PST-{clean.replace(' ', '-')}"


def primary_shadow_tier_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def merge_primary_shadow_tier_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_scheduled_feature_view_snapshots_for_tier(
    items: list[ScheduledFeatureViewSnapshot],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_primary_shadow_tiers_from_snapshot(items: list[ScheduledFeatureViewSnapshot]) -> list[PrimaryShadowTier]:
    out: list[PrimaryShadowTier] = []
    for item in items:
        derived = new_primary_shadow_tier(item.code + "-copy", item.label())
        out.append(derived)
    return out


def resolve_primary_shadow_tier(item: PrimaryShadowTier) -> float:
    return feature_view_group_weight(4, True)
