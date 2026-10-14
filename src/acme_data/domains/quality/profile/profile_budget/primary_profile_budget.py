"""Primary profile budgets: the record, its validation rules, stores, views, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.check_run.variance.check_run_digest import CheckRunDigest, check_run_digest_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize, truncate


class PrimaryProfileBudgetStatus(StrEnum):
    """Where a primary profile budget is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PrimaryProfileBudget:
    """A primary profile budget as the profile team keeps it."""

    code: str
    label: str
    category: str
    maximum: float
    starts_at: int
    status: PrimaryProfileBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryProfileBudgetStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PrimaryProfileBudgetStatus) -> bool:
        match self.status:
            case PrimaryProfileBudgetStatus.OPEN:
                match next_:
                    case PrimaryProfileBudgetStatus.IN_REVIEW | PrimaryProfileBudgetStatus.REOPENED:
                        return True
                return False
            case PrimaryProfileBudgetStatus.IN_REVIEW:
                return next_ == PrimaryProfileBudgetStatus.RESOLVED
            case PrimaryProfileBudgetStatus.RESOLVED:
                return next_ == PrimaryProfileBudgetStatus.ARCHIVED
            case PrimaryProfileBudgetStatus.REOPENED:
                return next_ == PrimaryProfileBudgetStatus.ARCHIVED
        return False

    def move_to(self, next_: PrimaryProfileBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary profile budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{'primary profile budget'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(self.maximum + float(self.starts_at), 2)

    def copy(self) -> PrimaryProfileBudget:
        return PrimaryProfileBudget(
            code=self.code,
            label=self.label,
            category=self.category,
            maximum=self.maximum,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_primary_profile_budget(code: str, label: str) -> PrimaryProfileBudget:
    """Starts a primary profile budget in status open."""
    return PrimaryProfileBudget(
        code=code,
        label=label,
        category="",
        maximum=0.0,
        starts_at=0,
        status=PrimaryProfileBudgetStatus.OPEN,
    )


class PrimaryProfileBudgetRule(Protocol):
    """A rule a primary profile budget must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryProfileBudget) -> list[str]: ...


@dataclass
class PrimaryProfileBudgetRequiredCodeRule:
    message: str

    def check(self, item: PrimaryProfileBudget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryProfileBudgetRequiredLabelRule:
    message: str

    def check(self, item: PrimaryProfileBudget) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryProfileBudgetCategoryLengthRule:
    max_length: int

    def check(self, item: PrimaryProfileBudget) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryProfileBudgetLabelLengthRule:
    max_length: int

    def check(self, item: PrimaryProfileBudget) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryProfileBudgetMaximumRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryProfileBudget) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class PrimaryProfileBudgetValidator:
    """Runs every rule of a primary profile budget."""

    rules: list[PrimaryProfileBudgetRule]

    def validate(self, item: PrimaryProfileBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryProfileBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryProfileBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_profile_budget_validator() -> PrimaryProfileBudgetValidator:
    return PrimaryProfileBudgetValidator(
        rules=[PrimaryProfileBudgetRequiredCodeRule(message="primary profile budget needs an entry"), PrimaryProfileBudgetRequiredLabelRule(message="primary profile budget needs an entry"), PrimaryProfileBudgetCategoryLengthRule(max_length=1000), PrimaryProfileBudgetLabelLengthRule(max_length=3600), PrimaryProfileBudgetMaximumRangeRule(min=6.3, max=1501.5)],
    )


class PrimaryProfileBudgetStore(Protocol):
    """Keeps primary profile budgets by code."""

    def find(self, code: str) -> PrimaryProfileBudget | None: ...

    def save(self, item: PrimaryProfileBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryProfileBudget]: ...


@dataclass
class MemoryPrimaryProfileBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryProfileBudget]
    order: list[str]

    def find(self, code: str) -> PrimaryProfileBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryProfileBudget) -> None:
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

    def list(self) -> list[PrimaryProfileBudget]:
        out: list[PrimaryProfileBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_profile_budget_store() -> PrimaryProfileBudgetStore:
    return MemoryPrimaryProfileBudgetStore(items={}, order=[])


@dataclass
class CachedPrimaryProfileBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryProfileBudgetStore
    entries: dict[str, PrimaryProfileBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryProfileBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryProfileBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryProfileBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryProfileBudget]:
        return self.inner.list()


def new_cached_primary_profile_budget_store(
    inner: MemoryPrimaryProfileBudgetStore,
    ttl: int,
    clock: Clock,
) -> PrimaryProfileBudgetStore:
    return CachedPrimaryProfileBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryProfileBudgetQuery:
    """Selects primary profile budgets. Empty fields match all."""

    category: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryProfileBudget) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryProfileBudget]) -> list[PrimaryProfileBudget]:
        matched: list[PrimaryProfileBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_profile_budgets(
    store: PrimaryProfileBudgetStore,
    query: PrimaryProfileBudgetQuery,
) -> list[PrimaryProfileBudget]:
    return query.apply(store.list())


@dataclass
class PrimaryProfileBudgetView:
    """How screens and exports show a primary profile budget."""

    code: str
    label: str
    category: str
    maximum_text: str
    starts_at: str
    status_label: str


def to_primary_profile_budget_view(item: PrimaryProfileBudget) -> PrimaryProfileBudgetView:
    return PrimaryProfileBudgetView(
        code=item.code,
        label=truncate(item.label, 80),
        category=truncate(item.category, 120),
        maximum_text=format(item.maximum, ".2f"),
        starts_at=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_primary_profile_budget_views(items: list[PrimaryProfileBudget]) -> list[PrimaryProfileBudgetView]:
    views: list[PrimaryProfileBudgetView] = []
    for item in items:
        views.append(to_primary_profile_budget_view(item))
    return views


def sum_primary_profile_budget_view(view: PrimaryProfileBudgetView) -> float:
    parsed_maximum = float(view.maximum_text)
    parsed_starts_at = int(view.starts_at)
    return parsed_maximum + float(parsed_starts_at)


@dataclass
class PrimaryProfileBudgetService:
    """Moves primary profile budgets through their life cycle and keeps a journal of what it did."""

    store: PrimaryProfileBudgetStore
    validator: PrimaryProfileBudgetValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary profile budget {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryProfileBudgetStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary profile budget {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryProfileBudgetStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_primary_profile_budget_service(
    store: PrimaryProfileBudgetStore,
    clock: Clock,
) -> PrimaryProfileBudgetService:
    return PrimaryProfileBudgetService(
        store=store,
        validator=default_primary_profile_budget_validator(),
        clock=clock,
        journal=[],
    )


def merge_primary_profile_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def primary_profile_budget_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def normalize_primary_profile_budget_code(code: str) -> str:
    """Puts a primary profile budget code in its canonical PPB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PPB-"):
        return clean
    return f"PPB-{clean.replace(' ', '-')}"


def summarize_check_run_digests_for_budget(items: list[CheckRunDigest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_primary_profile_budgets_from_digest(items: list[CheckRunDigest]) -> list[PrimaryProfileBudget]:
    out: list[PrimaryProfileBudget] = []
    for item in items:
        derived = new_primary_profile_budget(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def settle_primary_profile_budget(item: PrimaryProfileBudget) -> str:
    return check_run_digest_bucket(item.adjusted_volume())
