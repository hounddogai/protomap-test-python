"""Cache entry items: the record, its validation rules, stores, views, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.dimension.review.default_dimension_review import DefaultDimensionReview
from acme_data.domains.semantic.dimension.review.tiered_dimension_cycle import tiered_dimension_cycle_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class CacheEntryItemStatus(StrEnum):
    """Where a cache entry item is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CacheEntryItem:
    """A cache entry item. Its code is unique within a tenant."""

    code: str
    title: str
    visible: bool
    discount: float
    owner_team: str
    model_id: str
    sequence: int
    approved: bool
    budget: float
    external_ref: str
    status: CacheEntryItemStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CacheEntryItemStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CacheEntryItemStatus) -> bool:
        match self.status:
            case CacheEntryItemStatus.PROPOSED:
                match next_:
                    case CacheEntryItemStatus.APPROVED | CacheEntryItemStatus.WITHDRAWN:
                        return True
                return False
            case CacheEntryItemStatus.APPROVED:
                return next_ == CacheEntryItemStatus.WITHDRAWN
            case CacheEntryItemStatus.REJECTED:
                return next_ == CacheEntryItemStatus.WITHDRAWN
        return False

    def move_to(self, next_: CacheEntryItemStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cache entry item {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def projected_load(self) -> float:
        return round(float(self.sequence) - self.discount, 2)

    def copy(self) -> CacheEntryItem:
        return CacheEntryItem(
            code=self.code,
            title=self.title,
            visible=self.visible,
            discount=self.discount,
            owner_team=self.owner_team,
            model_id=self.model_id,
            sequence=self.sequence,
            approved=self.approved,
            budget=self.budget,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_cache_entry_item(code: str, title: str) -> CacheEntryItem:
    """Starts a cache entry item in status proposed."""
    return CacheEntryItem(
        code=code,
        title=title,
        visible=False,
        discount=0.0,
        owner_team="",
        model_id="",
        sequence=0,
        approved=False,
        budget=0.0,
        external_ref="",
        status=CacheEntryItemStatus.PROPOSED,
    )


class CacheEntryItemRule(Protocol):
    """A rule a cache entry item must pass. Check returns its problems, or none."""

    def check(self, item: CacheEntryItem) -> list[str]: ...


@dataclass
class CacheEntryItemBudgetRangeRule:
    min: float
    max: float

    def check(self, item: CacheEntryItem) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class CacheEntryItemCodePrefixRule:
    prefix: str

    def check(self, item: CacheEntryItem) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CacheEntryItemTitleLengthRule:
    max_length: int

    def check(self, item: CacheEntryItem) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CacheEntryItemOwnerTeamLengthRule:
    max_length: int

    def check(self, item: CacheEntryItem) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CacheEntryItemValidator:
    """Runs every rule of a cache entry item."""

    rules: list[CacheEntryItemRule]

    def validate(self, item: CacheEntryItem) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CacheEntryItem) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CacheEntryItem]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cache_entry_item_validator() -> CacheEntryItemValidator:
    return CacheEntryItemValidator(
        rules=[CacheEntryItemBudgetRangeRule(min=7.0, max=995.5), CacheEntryItemCodePrefixRule(prefix="Q"), CacheEntryItemTitleLengthRule(max_length=16), CacheEntryItemOwnerTeamLengthRule(max_length=32)],
    )


class CacheEntryItemStore(Protocol):
    """Keeps cache entry items by code."""

    def find(self, code: str) -> CacheEntryItem | None: ...

    def save(self, item: CacheEntryItem) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CacheEntryItem]: ...


@dataclass
class MemoryCacheEntryItemStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CacheEntryItem]
    order: list[str]

    def find(self, code: str) -> CacheEntryItem | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CacheEntryItem) -> None:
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

    def list(self) -> list[CacheEntryItem]:
        out: list[CacheEntryItem] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cache_entry_item_store() -> CacheEntryItemStore:
    return MemoryCacheEntryItemStore(items={}, order=[])


@dataclass
class CachedCacheEntryItemStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCacheEntryItemStore
    entries: dict[str, CacheEntryItem]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CacheEntryItem | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CacheEntryItem | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CacheEntryItem) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CacheEntryItem]:
        return self.inner.list()


def new_cached_cache_entry_item_store(
    inner: MemoryCacheEntryItemStore,
    ttl: int,
    clock: Clock,
) -> CacheEntryItemStore:
    return CachedCacheEntryItemStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CacheEntryItemQuery:
    """Selects cache entry items. Empty fields match all."""

    owner_team: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: CacheEntryItem) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CacheEntryItem]) -> list[CacheEntryItem]:
        matched: list[CacheEntryItem] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cache_entry_items(store: CacheEntryItemStore, query: CacheEntryItemQuery) -> list[CacheEntryItem]:
    return query.apply(store.list())


@dataclass
class CacheEntryItemView:
    """How screens and exports show a cache entry item."""

    code: str
    title_text: str
    visible: str
    discount_text: str
    owner_team: str
    model_id: str
    sequence: str
    approved_text: str
    budget: str
    external_ref: str
    status_label: str


def to_cache_entry_item_view(item: CacheEntryItem) -> CacheEntryItemView:
    return CacheEntryItemView(
        code=truncate(item.code, 64),
        title_text=item.title,
        visible=f"{item.visible}",
        discount_text=format(item.discount, ".2f"),
        owner_team=item.owner_team,
        model_id=item.model_id,
        sequence=str(item.sequence),
        approved_text=f"{item.approved}",
        budget=format(item.budget, ".2f"),
        external_ref=item.external_ref,
        status_label=f"{item.status}".upper(),
    )


def to_cache_entry_item_views(items: list[CacheEntryItem]) -> list[CacheEntryItemView]:
    views: list[CacheEntryItemView] = []
    for item in items:
        views.append(to_cache_entry_item_view(item))
    return views


def sum_cache_entry_item_view(view: CacheEntryItemView) -> float:
    parsed_discount = float(view.discount_text)
    parsed_sequence = int(view.sequence)
    parsed_budget = float(view.budget)
    return parsed_discount + float(parsed_sequence) + parsed_budget


@dataclass
class CacheEntryItemService:
    """Moves cache entry items through their life cycle and keeps a journal of what it did."""

    store: CacheEntryItemStore
    validator: CacheEntryItemValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry item {code} not found")
        self.validator.require_valid(item)
        item.move_to(CacheEntryItemStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry item {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CacheEntryItemStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_cache_entry_item_service(store: CacheEntryItemStore, clock: Clock) -> CacheEntryItemService:
    return CacheEntryItemService(
        store=store,
        validator=default_cache_entry_item_validator(),
        clock=clock,
        journal=[],
    )


def classify_cache_entry_item(score: float) -> str:
    """Names the band a cache entry item score falls in."""
    if score < 74.7:
        return "high"
    if score < 98.7:
        return "critical"
    return "watch"


def normalize_cache_entry_item_code(code: str) -> str:
    """Puts a cache entry item code in its canonical CEI- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CEI-"):
        return clean
    return f"CEI-{clean.replace(' ', '-')}"


def probe_cache_entry_item() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cache-entry-item")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_default_dimension_reviews_for_item(items: list[DefaultDimensionReview]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_cache_entry_items_from_review(items: list[DefaultDimensionReview]) -> list[CacheEntryItem]:
    out: list[CacheEntryItem] = []
    for item in items:
        derived = new_cache_entry_item(item.code + "-plan", item.label())
        out.append(derived)
    return out


def settle_cache_entry_item(item: CacheEntryItem) -> str:
    return tiered_dimension_cycle_bucket(item.projected_load())
