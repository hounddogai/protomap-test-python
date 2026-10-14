"""Query plan items: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.join_path.path_schedule.fallback_join_path_schedule import (
    classify_fallback_join_path_schedule,
)
from acme_data.domains.semantic.join_path.path_schedule.fallback_join_path_tier import FallbackJoinPathTier
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class QueryPlanItemStatus(StrEnum):
    """Where a query plan item is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class QueryPlanItem:
    """The record of a query plan item and its current status."""

    code: str
    name: str
    schema_version: int
    watermark: int
    description: str
    active: bool
    external_ref: str
    status: QueryPlanItemStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryPlanItemStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: QueryPlanItemStatus) -> bool:
        match self.status:
            case QueryPlanItemStatus.PROPOSED:
                return next_ == QueryPlanItemStatus.APPROVED or next_ == QueryPlanItemStatus.REJECTED
            case QueryPlanItemStatus.APPROVED:
                return next_ == QueryPlanItemStatus.REJECTED
            case QueryPlanItemStatus.REJECTED:
                match next_:
                    case QueryPlanItemStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: QueryPlanItemStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query plan item {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def effective_total(self) -> float:
        return round(float(self.schema_version) + float(self.watermark), 2)

    def copy(self) -> QueryPlanItem:
        return QueryPlanItem(
            code=self.code,
            name=self.name,
            schema_version=self.schema_version,
            watermark=self.watermark,
            description=self.description,
            active=self.active,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_query_plan_item(code: str, name: str) -> QueryPlanItem:
    """Starts a query plan item in status proposed."""
    return QueryPlanItem(
        code=code,
        name=name,
        schema_version=0,
        watermark=0,
        description="",
        active=False,
        external_ref="",
        status=QueryPlanItemStatus.PROPOSED,
    )


class QueryPlanItemRule(Protocol):
    """A rule a query plan item must pass. Check returns its problems, or none."""

    def check(self, item: QueryPlanItem) -> list[str]: ...


@dataclass
class QueryPlanItemDescriptionLengthRule:
    max_length: int

    def check(self, item: QueryPlanItem) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryPlanItemRequiredExternalRefRule:
    message: str

    def check(self, item: QueryPlanItem) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryPlanItemCodePrefixRule:
    prefix: str

    def check(self, item: QueryPlanItem) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class QueryPlanItemExternalRefLengthRule:
    max_length: int

    def check(self, item: QueryPlanItem) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryPlanItemNameLengthRule:
    max_length: int

    def check(self, item: QueryPlanItem) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryPlanItemActiveGuardRule:
    limit: int

    def check(self, item: QueryPlanItem) -> list[str]:
        if item.active and item.schema_version > self.limit:
            return [f"schema version {item.schema_version} exceeds {self.limit} while active"]
        return []


@dataclass
class QueryPlanItemValidator:
    """Runs every rule of a query plan item."""

    rules: list[QueryPlanItemRule]

    def validate(self, item: QueryPlanItem) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: QueryPlanItem) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryPlanItem]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_plan_item_validator() -> QueryPlanItemValidator:
    return QueryPlanItemValidator(
        rules=[QueryPlanItemDescriptionLengthRule(max_length=255), QueryPlanItemRequiredExternalRefRule(message="query plan item needs this field"), QueryPlanItemCodePrefixRule(prefix="ACM"), QueryPlanItemExternalRefLengthRule(max_length=86400), QueryPlanItemNameLengthRule(max_length=1000), QueryPlanItemActiveGuardRule(limit=64)],
    )


class QueryPlanItemStore(Protocol):
    """Keeps query plan items by code."""

    def find(self, code: str) -> QueryPlanItem | None: ...

    def save(self, item: QueryPlanItem) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryPlanItem]: ...


@dataclass
class MemoryQueryPlanItemStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryPlanItem]
    order: list[str]

    def find(self, code: str) -> QueryPlanItem | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryPlanItem) -> None:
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

    def list(self) -> list[QueryPlanItem]:
        out: list[QueryPlanItem] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_plan_item_store() -> QueryPlanItemStore:
    return MemoryQueryPlanItemStore(items={}, order=[])


@dataclass
class CachedQueryPlanItemStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryPlanItemStore
    entries: dict[str, QueryPlanItem]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryPlanItem | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryPlanItem | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryPlanItem) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryPlanItem]:
        return self.inner.list()


def new_cached_query_plan_item_store(inner: MemoryQueryPlanItemStore, ttl: int, clock: Clock) -> QueryPlanItemStore:
    return CachedQueryPlanItemStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QueryPlanItemQuery:
    """Selects query plan items. Empty fields match all."""

    name: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: QueryPlanItem) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryPlanItem]) -> list[QueryPlanItem]:
        matched: list[QueryPlanItem] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_plan_items(store: QueryPlanItemStore, query: QueryPlanItemQuery) -> list[QueryPlanItem]:
    return query.apply(store.list())


class QueryPlanItemFactor(Protocol):
    """One step of the query plan item calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryPlanItem, value: float) -> float: ...


@dataclass
class MinimumQueryPlanItemAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: QueryPlanItem, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedQueryPlanItemAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: QueryPlanItem, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingQueryPlanItemAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: QueryPlanItem, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class QueryPlanItemEngine:
    """Runs the query plan item steps in order and keeps a trace of each."""

    steps: list[QueryPlanItemFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: QueryPlanItem) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[QueryPlanItem]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_query_plan_item_engine(flags: Registry) -> QueryPlanItemEngine:
    return QueryPlanItemEngine(
        steps=[MinimumQueryPlanItemAdjuster(minimum=5.3), FlaggedQueryPlanItemAdjuster(flags=flags, flag="query-plan-item-global", percent=9.2), RoundingQueryPlanItemAdjuster(step=0.1)],
        trace=[],
        floor=3.1,
        ceiling=70427.0,
    )


@dataclass
class QueryPlanItemView:
    """How screens and exports show a query plan item."""

    code_text: str
    name: str
    schema_version: str
    watermark: str
    description_text: str
    active: str
    external_ref: str
    status_label: str


def to_query_plan_item_view(item: QueryPlanItem) -> QueryPlanItemView:
    return QueryPlanItemView(
        code_text=item.code,
        name=item.name,
        schema_version=str(item.schema_version),
        watermark=str(item.watermark),
        description_text=truncate(item.description, 64),
        active=f"{item.active}",
        external_ref=truncate(item.external_ref, 64),
        status_label=f"{item.status}".upper(),
    )


def to_query_plan_item_views(items: list[QueryPlanItem]) -> list[QueryPlanItemView]:
    views: list[QueryPlanItemView] = []
    for item in items:
        views.append(to_query_plan_item_view(item))
    return views


def sum_query_plan_item_view(view: QueryPlanItemView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_watermark = int(view.watermark)
    return float(parsed_schema_version) + float(parsed_watermark)


@dataclass
class QueryPlanItemManager:
    """Moves query plan items through their life cycle and keeps a journal of what it did."""

    store: QueryPlanItemStore
    validator: QueryPlanItemValidator
    clock: Clock
    journal: list[str]
    engine: QueryPlanItemEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query plan item {code} not found")
        self.validator.require_valid(item)
        item.move_to(QueryPlanItemStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query plan item {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(QueryPlanItemStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"query plan item {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_query_plan_item_manager(store: QueryPlanItemStore, clock: Clock, flags: Registry) -> QueryPlanItemManager:
    return QueryPlanItemManager(
        store=store,
        validator=default_query_plan_item_validator(),
        clock=clock,
        journal=[],
        engine=default_query_plan_item_engine(flags),
    )


def classify_query_plan_item(score: float) -> str:
    """Names the band a query plan item score falls in."""
    if score < 23.3:
        return "elevated"
    if score < 42.3:
        return "minimal"
    if score < 55.7:
        return "high"
    if score < 93.0:
        return "low"
    return "critical"


def query_plan_item_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 15523.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 15523.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_fallback_join_path_tiers_for_item(items: list[FallbackJoinPathTier]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_query_plan_items_from_tier(items: list[FallbackJoinPathTier]) -> list[QueryPlanItem]:
    out: list[QueryPlanItem] = []
    for item in items:
        derived = new_query_plan_item(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def summarize_query_plan_item(item: QueryPlanItem) -> str:
    return classify_fallback_join_path_schedule(item.effective_total())
