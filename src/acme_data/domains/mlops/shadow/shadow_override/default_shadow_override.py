"""Default shadow overrides: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.training_run.pending_run_manifest.primary_training_run_budget import (
    PrimaryTrainingRunBudget,
)
from acme_data.domains.mlops.training_run.pending_run_manifest.seasonal_training_run_manifest import (
    classify_seasonal_training_run_manifest,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultShadowOverrideStatus(StrEnum):
    """Where a default shadow override is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DefaultShadowOverride:
    """One default shadow override, with what the planners need to act on it."""

    code: str
    name: str
    category: str
    approved: bool
    threshold: float
    quantity: int
    status: DefaultShadowOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultShadowOverrideStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DefaultShadowOverrideStatus) -> bool:
        match self.status:
            case DefaultShadowOverrideStatus.PLANNED:
                return next_ == DefaultShadowOverrideStatus.COMPLETED or next_ == DefaultShadowOverrideStatus.CANCELLED
            case DefaultShadowOverrideStatus.SCHEDULED:
                return next_ == DefaultShadowOverrideStatus.IN_PROGRESS or next_ == DefaultShadowOverrideStatus.COMPLETED
            case DefaultShadowOverrideStatus.IN_PROGRESS:
                match next_:
                    case DefaultShadowOverrideStatus.COMPLETED | DefaultShadowOverrideStatus.CANCELLED:
                        return True
                return False
            case DefaultShadowOverrideStatus.COMPLETED:
                match next_:
                    case DefaultShadowOverrideStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultShadowOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default shadow override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def weighted_load(self) -> float:
        return round(self.threshold + float(self.quantity), 2)

    def copy(self) -> DefaultShadowOverride:
        return DefaultShadowOverride(
            code=self.code,
            name=self.name,
            category=self.category,
            approved=self.approved,
            threshold=self.threshold,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_default_shadow_override(code: str, name: str) -> DefaultShadowOverride:
    """Starts a default shadow override in status planned."""
    return DefaultShadowOverride(
        code=code,
        name=name,
        category="",
        approved=False,
        threshold=0.0,
        quantity=0,
        status=DefaultShadowOverrideStatus.PLANNED,
    )


class DefaultShadowOverrideRule(Protocol):
    """A rule a default shadow override must pass. Check returns its problems, or none."""

    def check(self, item: DefaultShadowOverride) -> list[str]: ...


@dataclass
class DefaultShadowOverrideQuantityRangeRule:
    min: int
    max: int

    def check(self, item: DefaultShadowOverride) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class DefaultShadowOverrideCategoryLengthRule:
    max_length: int

    def check(self, item: DefaultShadowOverride) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultShadowOverrideNameLengthRule:
    max_length: int

    def check(self, item: DefaultShadowOverride) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultShadowOverrideRequiredCodeRule:
    message: str

    def check(self, item: DefaultShadowOverride) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultShadowOverrideRequiredNameRule:
    message: str

    def check(self, item: DefaultShadowOverride) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultShadowOverrideApprovedGuardRule:
    limit: float

    def check(self, item: DefaultShadowOverride) -> list[str]:
        if item.approved and item.threshold > self.limit:
            return [f"threshold {item.threshold} exceeds {self.limit} while approved"]
        return []


@dataclass
class DefaultShadowOverrideValidator:
    """Runs every rule of a default shadow override."""

    rules: list[DefaultShadowOverrideRule]

    def validate(self, item: DefaultShadowOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultShadowOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultShadowOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_shadow_override_validator() -> DefaultShadowOverrideValidator:
    return DefaultShadowOverrideValidator(
        rules=[DefaultShadowOverrideQuantityRangeRule(min=16, max=3600), DefaultShadowOverrideCategoryLengthRule(max_length=16), DefaultShadowOverrideNameLengthRule(max_length=255), DefaultShadowOverrideRequiredCodeRule(message="default shadow override needs an entry"), DefaultShadowOverrideRequiredNameRule(message="default shadow override needs an entry"), DefaultShadowOverrideApprovedGuardRule(limit=4.5)],
    )


class DefaultShadowOverrideStore(Protocol):
    """Keeps default shadow overrides by code."""

    def find(self, code: str) -> DefaultShadowOverride | None: ...

    def save(self, item: DefaultShadowOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultShadowOverride]: ...


@dataclass
class MemoryDefaultShadowOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultShadowOverride]
    order: list[str]

    def find(self, code: str) -> DefaultShadowOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultShadowOverride) -> None:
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

    def list(self) -> list[DefaultShadowOverride]:
        out: list[DefaultShadowOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_shadow_override_store() -> DefaultShadowOverrideStore:
    return MemoryDefaultShadowOverrideStore(items={}, order=[])


@dataclass
class CachedDefaultShadowOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultShadowOverrideStore
    entries: dict[str, DefaultShadowOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultShadowOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultShadowOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultShadowOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultShadowOverride]:
        return self.inner.list()


def new_cached_default_shadow_override_store(
    inner: MemoryDefaultShadowOverrideStore,
    ttl: int,
    clock: Clock,
) -> DefaultShadowOverrideStore:
    return CachedDefaultShadowOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultShadowOverrideQuery:
    """Selects default shadow overrides. Empty fields match all."""

    category: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultShadowOverride) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultShadowOverride]) -> list[DefaultShadowOverride]:
        matched: list[DefaultShadowOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_shadow_overrides(
    store: DefaultShadowOverrideStore,
    query: DefaultShadowOverrideQuery,
) -> list[DefaultShadowOverride]:
    return query.apply(store.list())


@dataclass
class DefaultShadowOverrideView:
    """How screens and exports show a default shadow override."""

    code: str
    name_text: str
    category: str
    approved_text: str
    threshold: str
    quantity_text: str
    status_label: str


def to_default_shadow_override_view(item: DefaultShadowOverride) -> DefaultShadowOverrideView:
    return DefaultShadowOverrideView(
        code=item.code,
        name_text=item.name,
        category=item.category,
        approved_text=f"{item.approved}",
        threshold=format(item.threshold, ".2f"),
        quantity_text=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_default_shadow_override_views(items: list[DefaultShadowOverride]) -> list[DefaultShadowOverrideView]:
    views: list[DefaultShadowOverrideView] = []
    for item in items:
        views.append(to_default_shadow_override_view(item))
    return views


def sum_default_shadow_override_view(view: DefaultShadowOverrideView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_quantity = int(view.quantity_text)
    return parsed_threshold + float(parsed_quantity)


@dataclass
class DefaultShadowOverrideReport:
    """Totals of default shadow overrides by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_default_shadow_override_report(
    title: str,
    items: list[DefaultShadowOverride],
    clock: Clock,
) -> DefaultShadowOverrideReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return DefaultShadowOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DefaultShadowOverrideDesk:
    """Moves default shadow overrides through their life cycle and keeps a journal of what it did."""

    store: DefaultShadowOverrideStore
    validator: DefaultShadowOverrideValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default shadow override {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultShadowOverrideStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default shadow override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultShadowOverrideStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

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


def new_default_shadow_override_desk(store: DefaultShadowOverrideStore, clock: Clock) -> DefaultShadowOverrideDesk:
    return DefaultShadowOverrideDesk(
        store=store,
        validator=default_default_shadow_override_validator(),
        clock=clock,
        journal=[],
    )


def default_shadow_override_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.85
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def default_shadow_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 17863.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 17863.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_default_shadow_override_code(code: str) -> str:
    """Puts a default shadow override code in its canonical DSO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DSO-"):
        return clean
    return f"DSO-{clean.replace(' ', '-')}"


def summarize_primary_training_run_budgets_for_override(items: list[PrimaryTrainingRunBudget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_default_shadow_overrides_from_budget(
    items: list[PrimaryTrainingRunBudget],
) -> list[DefaultShadowOverride]:
    out: list[DefaultShadowOverride] = []
    for item in items:
        derived = new_default_shadow_override(item.code + "-plan", item.label())
        out.append(derived)
    return out


def compute_default_shadow_override(item: DefaultShadowOverride) -> str:
    return classify_seasonal_training_run_manifest(item.weighted_load())
