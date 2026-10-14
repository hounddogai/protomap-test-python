"""Manual query cost estimates: the record, its validation rules, stores, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.chargeback.ledger.chargeback_entry import chargeback_entry_bucket
from acme_data.domains.costops.chargeback.ledger.tiered_chargeback_ledger import TieredChargebackLedger
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class ManualQueryCostEstimateStatus(StrEnum):
    """Where a manual query cost estimate is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ManualQueryCostEstimate:
    """One manual query cost estimate, with what the planners need to act on it."""

    code: str
    title: str
    schema_version: int
    category: str
    tags: list[str]
    minimum: float
    segment: str
    grace_days: int
    notes: str
    status: ManualQueryCostEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualQueryCostEstimateStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ManualQueryCostEstimateStatus) -> bool:
        match self.status:
            case ManualQueryCostEstimateStatus.PROPOSED:
                match next_:
                    case ManualQueryCostEstimateStatus.APPROVED:
                        return True
                return False
            case ManualQueryCostEstimateStatus.APPROVED:
                match next_:
                    case ManualQueryCostEstimateStatus.REJECTED:
                        return True
                return False
            case ManualQueryCostEstimateStatus.REJECTED:
                return next_ == ManualQueryCostEstimateStatus.WITHDRAWN
        return False

    def move_to(self, next_: ManualQueryCostEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual query cost estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_volume(self) -> float:
        return round(float(self.grace_days) - self.minimum, 2)

    def copy(self) -> ManualQueryCostEstimate:
        return ManualQueryCostEstimate(
            code=self.code,
            title=self.title,
            schema_version=self.schema_version,
            category=self.category,
            tags=self.tags,
            minimum=self.minimum,
            segment=self.segment,
            grace_days=self.grace_days,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_manual_query_cost_estimate(code: str, title: str) -> ManualQueryCostEstimate:
    """Starts a manual query cost estimate in status proposed."""
    return ManualQueryCostEstimate(
        code=code,
        title=title,
        schema_version=0,
        category="",
        tags=[],
        minimum=0.0,
        segment="",
        grace_days=0,
        notes="",
        status=ManualQueryCostEstimateStatus.PROPOSED,
    )


class ManualQueryCostEstimateRule(Protocol):
    """A rule a manual query cost estimate must pass. Check returns its problems, or none."""

    def check(self, item: ManualQueryCostEstimate) -> list[str]: ...


@dataclass
class ManualQueryCostEstimateGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: ManualQueryCostEstimate) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualQueryCostEstimateSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: ManualQueryCostEstimate) -> list[str]:
        value = item.schema_version
        if value < self.min or value > self.max:
            return [f"schema version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualQueryCostEstimateSegmentLengthRule:
    max_length: int

    def check(self, item: ManualQueryCostEstimate) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualQueryCostEstimateCodeLengthRule:
    max_length: int

    def check(self, item: ManualQueryCostEstimate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualQueryCostEstimateRequiredTitleRule:
    message: str

    def check(self, item: ManualQueryCostEstimate) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualQueryCostEstimateValidator:
    """Runs every rule of a manual query cost estimate."""

    rules: list[ManualQueryCostEstimateRule]

    def validate(self, item: ManualQueryCostEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualQueryCostEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualQueryCostEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_query_cost_estimate_validator() -> ManualQueryCostEstimateValidator:
    return ManualQueryCostEstimateValidator(
        rules=[ManualQueryCostEstimateGraceDaysRangeRule(min=32, max=1000), ManualQueryCostEstimateSchemaVersionRangeRule(min=255, max=3600), ManualQueryCostEstimateSegmentLengthRule(max_length=3600), ManualQueryCostEstimateCodeLengthRule(max_length=32), ManualQueryCostEstimateRequiredTitleRule(message="manual query cost estimate needs an entry")],
    )


class ManualQueryCostEstimateStore(Protocol):
    """Keeps manual query cost estimates by code."""

    def find(self, code: str) -> ManualQueryCostEstimate | None: ...

    def save(self, item: ManualQueryCostEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualQueryCostEstimate]: ...


@dataclass
class MemoryManualQueryCostEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualQueryCostEstimate]
    order: list[str]

    def find(self, code: str) -> ManualQueryCostEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualQueryCostEstimate) -> None:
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

    def list(self) -> list[ManualQueryCostEstimate]:
        out: list[ManualQueryCostEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_query_cost_estimate_store() -> ManualQueryCostEstimateStore:
    return MemoryManualQueryCostEstimateStore(items={}, order=[])


@dataclass
class CachedManualQueryCostEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualQueryCostEstimateStore
    entries: dict[str, ManualQueryCostEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualQueryCostEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualQueryCostEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualQueryCostEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualQueryCostEstimate]:
        return self.inner.list()


def new_cached_manual_query_cost_estimate_store(
    inner: MemoryManualQueryCostEstimateStore,
    ttl: int,
    clock: Clock,
) -> ManualQueryCostEstimateStore:
    return CachedManualQueryCostEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualQueryCostEstimateQuery:
    """Selects manual query cost estimates. Empty fields match all."""

    category: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualQueryCostEstimate) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualQueryCostEstimate]) -> list[ManualQueryCostEstimate]:
        matched: list[ManualQueryCostEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_query_cost_estimates(
    store: ManualQueryCostEstimateStore,
    query: ManualQueryCostEstimateQuery,
) -> list[ManualQueryCostEstimate]:
    return query.apply(store.list())


@dataclass
class ManualQueryCostEstimateCoordinator:
    """Moves manual query cost estimates through their life cycle and keeps a journal of what it did."""

    store: ManualQueryCostEstimateStore
    validator: ManualQueryCostEstimateValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual query cost estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualQueryCostEstimateStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual query cost estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualQueryCostEstimateStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_manual_query_cost_estimate_coordinator(
    store: ManualQueryCostEstimateStore,
    clock: Clock,
) -> ManualQueryCostEstimateCoordinator:
    return ManualQueryCostEstimateCoordinator(
        store=store,
        validator=default_manual_query_cost_estimate_validator(),
        clock=clock,
        journal=[],
    )


def manual_query_cost_estimate_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def manual_query_cost_estimate_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.18
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_tiered_chargeback_ledgers_for_estimate(items: list[TieredChargebackLedger]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_manual_query_cost_estimates_from_ledger(
    items: list[TieredChargebackLedger],
) -> list[ManualQueryCostEstimate]:
    out: list[ManualQueryCostEstimate] = []
    for item in items:
        derived = new_manual_query_cost_estimate(item.code + "-next", item.label())
        out.append(derived)
    return out


def score_manual_query_cost_estimate(item: ManualQueryCostEstimate) -> str:
    return chargeback_entry_bucket(item.effective_volume())
