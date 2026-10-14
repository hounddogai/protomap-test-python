"""Chargeback budgets: the record, its validation rules, stores, views, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.budget.bundle.primary_budget_notice import primary_budget_notice_weight
from acme_data.domains.costops.budget.bundle.weighted_budget_bundle import WeightedBudgetBundle
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class ChargebackBudgetStatus(StrEnum):
    """Where a chargeback budget is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ChargebackBudget:
    """The record of a chargeback budget and its current status."""

    code: str
    name: str
    feature_name: str
    title: str
    sample_rate: float
    discount: float
    freshness_hours: int
    watermark: int
    status: ChargebackBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ChargebackBudgetStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ChargebackBudgetStatus) -> bool:
        match self.status:
            case ChargebackBudgetStatus.NEW:
                return next_ == ChargebackBudgetStatus.FAILED
            case ChargebackBudgetStatus.QUEUED:
                match next_:
                    case ChargebackBudgetStatus.RUNNING | ChargebackBudgetStatus.DONE:
                        return True
                return False
            case ChargebackBudgetStatus.RUNNING:
                match next_:
                    case ChargebackBudgetStatus.DONE | ChargebackBudgetStatus.FAILED:
                        return True
                return False
            case ChargebackBudgetStatus.DONE:
                match next_:
                    case ChargebackBudgetStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ChargebackBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"chargeback budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def effective_value(self) -> float:
        return round(float(self.freshness_hours) * self.discount, 2)

    def copy(self) -> ChargebackBudget:
        return ChargebackBudget(
            code=self.code,
            name=self.name,
            feature_name=self.feature_name,
            title=self.title,
            sample_rate=self.sample_rate,
            discount=self.discount,
            freshness_hours=self.freshness_hours,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_chargeback_budget(code: str, name: str) -> ChargebackBudget:
    """Starts a chargeback budget in status new."""
    return ChargebackBudget(
        code=code,
        name=name,
        feature_name="",
        title="",
        sample_rate=0.0,
        discount=0.0,
        freshness_hours=0,
        watermark=0,
        status=ChargebackBudgetStatus.NEW,
    )


class ChargebackBudgetRule(Protocol):
    """A rule a chargeback budget must pass. Check returns its problems, or none."""

    def check(self, item: ChargebackBudget) -> list[str]: ...


@dataclass
class ChargebackBudgetRequiredNameRule:
    message: str

    def check(self, item: ChargebackBudget) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ChargebackBudgetCodePrefixRule:
    prefix: str

    def check(self, item: ChargebackBudget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ChargebackBudgetRequiredFeatureNameRule:
    message: str

    def check(self, item: ChargebackBudget) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class ChargebackBudgetAllowedTitleRule:
    allowed: list[str]

    def check(self, item: ChargebackBudget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is not allowed"]
        return []


@dataclass
class ChargebackBudgetFeatureNameLengthRule:
    max_length: int

    def check(self, item: ChargebackBudget) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ChargebackBudgetCodeLengthRule:
    max_length: int

    def check(self, item: ChargebackBudget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ChargebackBudgetValidator:
    """Runs every rule of a chargeback budget."""

    rules: list[ChargebackBudgetRule]

    def validate(self, item: ChargebackBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ChargebackBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ChargebackBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_chargeback_budget_validator() -> ChargebackBudgetValidator:
    return ChargebackBudgetValidator(
        rules=[ChargebackBudgetRequiredNameRule(message="chargeback budget needs a value"), ChargebackBudgetCodePrefixRule(prefix="Q"), ChargebackBudgetRequiredFeatureNameRule(message="chargeback budget needs a value"), ChargebackBudgetAllowedTitleRule(allowed=["adaptive", "capped"]), ChargebackBudgetFeatureNameLengthRule(max_length=32), ChargebackBudgetCodeLengthRule(max_length=32)],
    )


class ChargebackBudgetStore(Protocol):
    """Keeps chargeback budgets by code."""

    def find(self, code: str) -> ChargebackBudget | None: ...

    def save(self, item: ChargebackBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ChargebackBudget]: ...


@dataclass
class MemoryChargebackBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ChargebackBudget]
    order: list[str]

    def find(self, code: str) -> ChargebackBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ChargebackBudget) -> None:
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

    def list(self) -> list[ChargebackBudget]:
        out: list[ChargebackBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_chargeback_budget_store() -> ChargebackBudgetStore:
    return MemoryChargebackBudgetStore(items={}, order=[])


@dataclass
class CachedChargebackBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryChargebackBudgetStore
    entries: dict[str, ChargebackBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ChargebackBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ChargebackBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ChargebackBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ChargebackBudget]:
        return self.inner.list()


def new_cached_chargeback_budget_store(
    inner: MemoryChargebackBudgetStore,
    ttl: int,
    clock: Clock,
) -> ChargebackBudgetStore:
    return CachedChargebackBudgetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ChargebackBudgetQuery:
    """Selects chargeback budgets. Empty fields match all."""

    name: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: ChargebackBudget) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ChargebackBudget]) -> list[ChargebackBudget]:
        matched: list[ChargebackBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_chargeback_budgets(store: ChargebackBudgetStore, query: ChargebackBudgetQuery) -> list[ChargebackBudget]:
    return query.apply(store.list())


@dataclass
class ChargebackBudgetView:
    """How screens and exports show a chargeback budget."""

    code: str
    name_text: str
    feature_name_text: str
    title: str
    sample_rate: str
    discount: str
    freshness_hours: str
    watermark_text: str
    status_label: str


def to_chargeback_budget_view(item: ChargebackBudget) -> ChargebackBudgetView:
    return ChargebackBudgetView(
        code=truncate(item.code, 40),
        name_text=item.name,
        feature_name_text=item.feature_name,
        title=item.title,
        sample_rate=format(item.sample_rate, ".2f"),
        discount=format(item.discount, ".2f"),
        freshness_hours=str(item.freshness_hours),
        watermark_text=str(item.watermark),
        status_label=f"{item.status}".upper(),
    )


def to_chargeback_budget_views(items: list[ChargebackBudget]) -> list[ChargebackBudgetView]:
    views: list[ChargebackBudgetView] = []
    for item in items:
        views.append(to_chargeback_budget_view(item))
    return views


def sum_chargeback_budget_view(view: ChargebackBudgetView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    parsed_discount = float(view.discount)
    parsed_freshness_hours = int(view.freshness_hours)
    return parsed_sample_rate + parsed_discount + float(parsed_freshness_hours)


@dataclass
class ChargebackBudgetWorkflow:
    """Moves chargeback budgets through their life cycle and keeps a journal of what it did."""

    store: ChargebackBudgetStore
    validator: ChargebackBudgetValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"chargeback budget {code} not found")
        self.validator.require_valid(item)
        item.move_to(ChargebackBudgetStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"chargeback budget {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ChargebackBudgetStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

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


def new_chargeback_budget_workflow(store: ChargebackBudgetStore, clock: Clock) -> ChargebackBudgetWorkflow:
    return ChargebackBudgetWorkflow(
        store=store,
        validator=default_chargeback_budget_validator(),
        clock=clock,
        journal=[],
    )


def chargeback_budget_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def chargeback_budget_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 55084.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 55084.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_chargeback_budget(score: float) -> str:
    """Names the band a chargeback budget score falls in."""
    if score < 10.6:
        return "watch"
    if score < 12.9:
        return "high"
    if score < 13.8:
        return "low"
    if score < 37.4:
        return "ok"
    return "medium"


def chargeback_budget_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.65
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_weighted_budget_bundles_for_budget(items: list[WeightedBudgetBundle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_chargeback_budgets_from_bundle(items: list[WeightedBudgetBundle]) -> list[ChargebackBudget]:
    out: list[ChargebackBudget] = []
    for item in items:
        derived = new_chargeback_budget(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def resolve_chargeback_budget(item: ChargebackBudget) -> float:
    return primary_budget_notice_weight(6, True)
