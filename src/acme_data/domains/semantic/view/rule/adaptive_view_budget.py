"""Adaptive view budgets: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize, truncate


class AdaptiveViewBudgetStatus(StrEnum):
    """Where a adaptive view budget is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class AdaptiveViewBudget:
    """The record of a adaptive view budget and its current status."""

    code: str
    label: str
    bytes_scanned: int
    attributes: dict[str, str]
    cost: float
    column: str
    currency: str
    phone: str
    sample_rate: float
    status: AdaptiveViewBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveViewBudgetStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveViewBudgetStatus) -> bool:
        match self.status:
            case AdaptiveViewBudgetStatus.CREATED:
                match next_:
                    case AdaptiveViewBudgetStatus.RETIRED:
                        return True
                return False
            case AdaptiveViewBudgetStatus.VALIDATED:
                return next_ == AdaptiveViewBudgetStatus.PUBLISHED or next_ == AdaptiveViewBudgetStatus.RETIRED
            case AdaptiveViewBudgetStatus.PUBLISHED:
                match next_:
                    case AdaptiveViewBudgetStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveViewBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive view budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_total(self) -> float:
        return round(float(self.bytes_scanned) + self.cost, 2)

    def copy(self) -> AdaptiveViewBudget:
        return AdaptiveViewBudget(
            code=self.code,
            label=self.label,
            bytes_scanned=self.bytes_scanned,
            attributes=self.attributes,
            cost=self.cost,
            column=self.column,
            currency=self.currency,
            phone=self.phone,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_adaptive_view_budget(code: str, label: str) -> AdaptiveViewBudget:
    """Starts a adaptive view budget in status created."""
    return AdaptiveViewBudget(
        code=code,
        label=label,
        bytes_scanned=0,
        attributes={},
        cost=0.0,
        column="",
        currency="",
        phone="",
        sample_rate=0.0,
        status=AdaptiveViewBudgetStatus.CREATED,
    )


class AdaptiveViewBudgetRule(Protocol):
    """A rule a adaptive view budget must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveViewBudget) -> list[str]: ...


@dataclass
class AdaptiveViewBudgetAllowedCodeRule:
    allowed: list[str]

    def check(self, item: AdaptiveViewBudget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is unknown"]
        return []


@dataclass
class AdaptiveViewBudgetRequiredCurrencyRule:
    message: str

    def check(self, item: AdaptiveViewBudget) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveViewBudgetRequiredColumnRule:
    message: str

    def check(self, item: AdaptiveViewBudget) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveViewBudgetColumnLengthRule:
    max_length: int

    def check(self, item: AdaptiveViewBudget) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveViewBudgetValidator:
    """Runs every rule of a adaptive view budget."""

    rules: list[AdaptiveViewBudgetRule]

    def validate(self, item: AdaptiveViewBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveViewBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveViewBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_view_budget_validator() -> AdaptiveViewBudgetValidator:
    return AdaptiveViewBudgetValidator(
        rules=[AdaptiveViewBudgetAllowedCodeRule(allowed=["manual", "global", "fallback"]), AdaptiveViewBudgetRequiredCurrencyRule(message="adaptive view budget needs a value"), AdaptiveViewBudgetRequiredColumnRule(message="adaptive view budget needs an entry"), AdaptiveViewBudgetColumnLengthRule(max_length=64)],
    )


class AdaptiveViewBudgetStore(Protocol):
    """Keeps adaptive view budgets by code."""

    def find(self, code: str) -> AdaptiveViewBudget | None: ...

    def save(self, item: AdaptiveViewBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveViewBudget]: ...


@dataclass
class MemoryAdaptiveViewBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveViewBudget]
    order: list[str]

    def find(self, code: str) -> AdaptiveViewBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveViewBudget) -> None:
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

    def list(self) -> list[AdaptiveViewBudget]:
        out: list[AdaptiveViewBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_view_budget_store() -> AdaptiveViewBudgetStore:
    return MemoryAdaptiveViewBudgetStore(items={}, order=[])


@dataclass
class CachedAdaptiveViewBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveViewBudgetStore
    entries: dict[str, AdaptiveViewBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveViewBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveViewBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveViewBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveViewBudget]:
        return self.inner.list()


def new_cached_adaptive_view_budget_store(
    inner: MemoryAdaptiveViewBudgetStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveViewBudgetStore:
    return CachedAdaptiveViewBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveViewBudgetQuery:
    """Selects adaptive view budgets. Empty fields match all."""

    label: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveViewBudget) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveViewBudget]) -> list[AdaptiveViewBudget]:
        matched: list[AdaptiveViewBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_view_budgets(
    store: AdaptiveViewBudgetStore,
    query: AdaptiveViewBudgetQuery,
) -> list[AdaptiveViewBudget]:
    return query.apply(store.list())


@dataclass
class AdaptiveViewBudgetView:
    """How screens and exports show a adaptive view budget."""

    code_text: str
    label: str
    bytes_scanned: str
    cost: str
    column: str
    currency: str
    phone_text: str
    sample_rate_text: str
    status_label: str


def to_adaptive_view_budget_view(item: AdaptiveViewBudget) -> AdaptiveViewBudgetView:
    return AdaptiveViewBudgetView(
        code_text=item.code,
        label=truncate(item.label, 40),
        bytes_scanned=str(item.bytes_scanned),
        cost=format(item.cost, ".2f"),
        column=item.column,
        currency=item.currency,
        phone_text=item.phone,
        sample_rate_text=format(item.sample_rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_view_budget_views(items: list[AdaptiveViewBudget]) -> list[AdaptiveViewBudgetView]:
    views: list[AdaptiveViewBudgetView] = []
    for item in items:
        views.append(to_adaptive_view_budget_view(item))
    return views


def sum_adaptive_view_budget_view(view: AdaptiveViewBudgetView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_cost = float(view.cost)
    parsed_sample_rate = float(view.sample_rate_text)
    return float(parsed_bytes_scanned) + parsed_cost + parsed_sample_rate


@dataclass
class AdaptiveViewBudgetCoordinator:
    """Moves adaptive view budgets through their life cycle and keeps a journal of what it did."""

    store: AdaptiveViewBudgetStore
    validator: AdaptiveViewBudgetValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive view budget {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveViewBudgetStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive view budget {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveViewBudgetStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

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


def new_adaptive_view_budget_coordinator(
    store: AdaptiveViewBudgetStore,
    clock: Clock,
) -> AdaptiveViewBudgetCoordinator:
    return AdaptiveViewBudgetCoordinator(
        store=store,
        validator=default_adaptive_view_budget_validator(),
        clock=clock,
        journal=[],
    )


def classify_adaptive_view_budget(score: float) -> str:
    """Names the band a adaptive view budget score falls in."""
    if score < 28.7:
        return "high"
    if score < 32.3:
        return "minimal"
    if score < 53.7:
        return "ok"
    if score < 84.7:
        return "elevated"
    return "medium"


def merge_adaptive_view_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_adaptive_view_budget_code(code: str) -> str:
    """Puts a adaptive view budget code in its canonical AVB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AVB-"):
        return clean
    return f"AVB-{clean.replace(' ', '-')}"
