"""Weighted purpose adjustments: the record, its validation rules, stores, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.retention.retention_batch.tiered_retention_entry import (
    TieredRetentionEntry,
    tiered_retention_entry_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedPurposeAdjustmentStatus(StrEnum):
    """Where a weighted purpose adjustment is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class WeightedPurposeAdjustment:
    """One weighted purpose adjustment, with what the planners need to act on it."""

    code: str
    label: str
    currency: str
    model_id: str
    capacity: int
    watermark: int
    threshold: float
    quantity: int
    external_ref: str
    budget: float
    status: WeightedPurposeAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedPurposeAdjustmentStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedPurposeAdjustmentStatus) -> bool:
        match self.status:
            case WeightedPurposeAdjustmentStatus.CREATED:
                return next_ == WeightedPurposeAdjustmentStatus.PUBLISHED or next_ == WeightedPurposeAdjustmentStatus.RETIRED
            case WeightedPurposeAdjustmentStatus.VALIDATED:
                match next_:
                    case WeightedPurposeAdjustmentStatus.PUBLISHED:
                        return True
                return False
            case WeightedPurposeAdjustmentStatus.PUBLISHED:
                return next_ == WeightedPurposeAdjustmentStatus.RETIRED
        return False

    def move_to(self, next_: WeightedPurposeAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted purpose adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def adjusted_exposure(self) -> float:
        return round(float(self.quantity) + self.threshold, 2)

    def copy(self) -> WeightedPurposeAdjustment:
        return WeightedPurposeAdjustment(
            code=self.code,
            label=self.label,
            currency=self.currency,
            model_id=self.model_id,
            capacity=self.capacity,
            watermark=self.watermark,
            threshold=self.threshold,
            quantity=self.quantity,
            external_ref=self.external_ref,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_weighted_purpose_adjustment(code: str, label: str) -> WeightedPurposeAdjustment:
    """Starts a weighted purpose adjustment in status created."""
    return WeightedPurposeAdjustment(
        code=code,
        label=label,
        currency="",
        model_id="",
        capacity=0,
        watermark=0,
        threshold=0.0,
        quantity=0,
        external_ref="",
        budget=0.0,
        status=WeightedPurposeAdjustmentStatus.CREATED,
    )


class WeightedPurposeAdjustmentRule(Protocol):
    """A rule a weighted purpose adjustment must pass. Check returns its problems, or none."""

    def check(self, item: WeightedPurposeAdjustment) -> list[str]: ...


@dataclass
class WeightedPurposeAdjustmentQuantityRangeRule:
    min: int
    max: int

    def check(self, item: WeightedPurposeAdjustment) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class WeightedPurposeAdjustmentCodePrefixRule:
    prefix: str

    def check(self, item: WeightedPurposeAdjustment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedPurposeAdjustmentRequiredLabelRule:
    message: str

    def check(self, item: WeightedPurposeAdjustment) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedPurposeAdjustmentValidator:
    """Runs every rule of a weighted purpose adjustment."""

    rules: list[WeightedPurposeAdjustmentRule]

    def validate(self, item: WeightedPurposeAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedPurposeAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedPurposeAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_purpose_adjustment_validator() -> WeightedPurposeAdjustmentValidator:
    return WeightedPurposeAdjustmentValidator(
        rules=[WeightedPurposeAdjustmentQuantityRangeRule(min=64, max=80), WeightedPurposeAdjustmentCodePrefixRule(prefix="REF"), WeightedPurposeAdjustmentRequiredLabelRule(message="weighted purpose adjustment needs a value")],
    )


class WeightedPurposeAdjustmentStore(Protocol):
    """Keeps weighted purpose adjustments by code."""

    def find(self, code: str) -> WeightedPurposeAdjustment | None: ...

    def save(self, item: WeightedPurposeAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedPurposeAdjustment]: ...


@dataclass
class MemoryWeightedPurposeAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedPurposeAdjustment]
    order: list[str]

    def find(self, code: str) -> WeightedPurposeAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedPurposeAdjustment) -> None:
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

    def list(self) -> list[WeightedPurposeAdjustment]:
        out: list[WeightedPurposeAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_purpose_adjustment_store() -> WeightedPurposeAdjustmentStore:
    return MemoryWeightedPurposeAdjustmentStore(items={}, order=[])


@dataclass
class CachedWeightedPurposeAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedPurposeAdjustmentStore
    entries: dict[str, WeightedPurposeAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedPurposeAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedPurposeAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedPurposeAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedPurposeAdjustment]:
        return self.inner.list()


def new_cached_weighted_purpose_adjustment_store(
    inner: MemoryWeightedPurposeAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> WeightedPurposeAdjustmentStore:
    return CachedWeightedPurposeAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedPurposeAdjustmentQuery:
    """Selects weighted purpose adjustments. Empty fields match all."""

    label: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedPurposeAdjustment) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedPurposeAdjustment]) -> list[WeightedPurposeAdjustment]:
        matched: list[WeightedPurposeAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_purpose_adjustments(
    store: WeightedPurposeAdjustmentStore,
    query: WeightedPurposeAdjustmentQuery,
) -> list[WeightedPurposeAdjustment]:
    return query.apply(store.list())


@dataclass
class WeightedPurposeAdjustmentReport:
    """Totals of weighted purpose adjustments by label."""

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


def build_weighted_purpose_adjustment_report(
    title: str,
    items: list[WeightedPurposeAdjustment],
    clock: Clock,
) -> WeightedPurposeAdjustmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return WeightedPurposeAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def weighted_purpose_adjustment_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def weighted_purpose_adjustment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 94767.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 94767.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_weighted_purpose_adjustment_code(code: str) -> str:
    """Puts a weighted purpose adjustment code in its canonical WPA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WPA-"):
        return clean
    return f"WPA-{clean.replace(' ', '-')}"


def summarize_tiered_retention_entries_for_adjustment(items: list[TieredRetentionEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_weighted_purpose_adjustments_from_entry(
    items: list[TieredRetentionEntry],
) -> list[WeightedPurposeAdjustment]:
    out: list[WeightedPurposeAdjustment] = []
    for item in items:
        derived = new_weighted_purpose_adjustment(item.code + "-next", item.label())
        out.append(derived)
    return out


def resolve_weighted_purpose_adjustment(item: WeightedPurposeAdjustment) -> float:
    return tiered_retention_entry_weight(9, True)
