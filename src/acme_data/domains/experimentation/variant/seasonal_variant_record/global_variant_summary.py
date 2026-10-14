"""Global variant summaries: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class GlobalVariantSummaryStatus(StrEnum):
    """Where a global variant summary is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class GlobalVariantSummary:
    """A global variant summary. Its code is unique within a tenant."""

    code: str
    label: str
    country: str
    cost: float
    limit: int
    approved: bool
    visible: bool
    ceiling: float
    status: GlobalVariantSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalVariantSummaryStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalVariantSummaryStatus) -> bool:
        match self.status:
            case GlobalVariantSummaryStatus.REQUESTED:
                return next_ == GlobalVariantSummaryStatus.GRANTED or next_ == GlobalVariantSummaryStatus.EXPIRED
            case GlobalVariantSummaryStatus.GRANTED:
                match next_:
                    case GlobalVariantSummaryStatus.REVOKED | GlobalVariantSummaryStatus.EXPIRED:
                        return True
                return False
            case GlobalVariantSummaryStatus.REVOKED:
                match next_:
                    case GlobalVariantSummaryStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalVariantSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global variant summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_value(self) -> float:
        return round(self.cost * self.ceiling, 2)

    def copy(self) -> GlobalVariantSummary:
        return GlobalVariantSummary(
            code=self.code,
            label=self.label,
            country=self.country,
            cost=self.cost,
            limit=self.limit,
            approved=self.approved,
            visible=self.visible,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_global_variant_summary(code: str, label: str) -> GlobalVariantSummary:
    """Starts a global variant summary in status requested."""
    return GlobalVariantSummary(
        code=code,
        label=label,
        country="",
        cost=0.0,
        limit=0,
        approved=False,
        visible=False,
        ceiling=0.0,
        status=GlobalVariantSummaryStatus.REQUESTED,
    )


class GlobalVariantSummaryRule(Protocol):
    """A rule a global variant summary must pass. Check returns its problems, or none."""

    def check(self, item: GlobalVariantSummary) -> list[str]: ...


@dataclass
class GlobalVariantSummaryCeilingRangeRule:
    min: float
    max: float

    def check(self, item: GlobalVariantSummary) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalVariantSummaryCostRangeRule:
    min: float
    max: float

    def check(self, item: GlobalVariantSummary) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalVariantSummaryCodeLengthRule:
    max_length: int

    def check(self, item: GlobalVariantSummary) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalVariantSummaryRequiredCodeRule:
    message: str

    def check(self, item: GlobalVariantSummary) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalVariantSummaryAllowedLabelRule:
    allowed: list[str]

    def check(self, item: GlobalVariantSummary) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is not allowed"]
        return []


@dataclass
class GlobalVariantSummaryApprovedGuardRule:
    limit: float

    def check(self, item: GlobalVariantSummary) -> list[str]:
        if item.approved and item.cost > self.limit:
            return [f"cost {item.cost} exceeds {self.limit} while approved"]
        return []


@dataclass
class GlobalVariantSummaryValidator:
    """Runs every rule of a global variant summary."""

    rules: list[GlobalVariantSummaryRule]

    def validate(self, item: GlobalVariantSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalVariantSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalVariantSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_variant_summary_validator() -> GlobalVariantSummaryValidator:
    return GlobalVariantSummaryValidator(
        rules=[GlobalVariantSummaryCeilingRangeRule(min=7.9, max=4960.4), GlobalVariantSummaryCostRangeRule(min=5.9, max=2758.1), GlobalVariantSummaryCodeLengthRule(max_length=16), GlobalVariantSummaryRequiredCodeRule(message="global variant summary needs this field"), GlobalVariantSummaryAllowedLabelRule(allowed=["pending"]), GlobalVariantSummaryApprovedGuardRule(limit=8.9)],
    )


class GlobalVariantSummaryStore(Protocol):
    """Keeps global variant summaries by code."""

    def find(self, code: str) -> GlobalVariantSummary | None: ...

    def save(self, item: GlobalVariantSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalVariantSummary]: ...


@dataclass
class MemoryGlobalVariantSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalVariantSummary]
    order: list[str]

    def find(self, code: str) -> GlobalVariantSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalVariantSummary) -> None:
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

    def list(self) -> list[GlobalVariantSummary]:
        out: list[GlobalVariantSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_variant_summary_store() -> GlobalVariantSummaryStore:
    return MemoryGlobalVariantSummaryStore(items={}, order=[])


@dataclass
class CachedGlobalVariantSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalVariantSummaryStore
    entries: dict[str, GlobalVariantSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalVariantSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalVariantSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalVariantSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalVariantSummary]:
        return self.inner.list()


def new_cached_global_variant_summary_store(
    inner: MemoryGlobalVariantSummaryStore,
    ttl: int,
    clock: Clock,
) -> GlobalVariantSummaryStore:
    return CachedGlobalVariantSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalVariantSummaryQuery:
    """Selects global variant summaries. Empty fields match all."""

    country: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalVariantSummary) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalVariantSummary]) -> list[GlobalVariantSummary]:
        matched: list[GlobalVariantSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_variant_summaries(
    store: GlobalVariantSummaryStore,
    query: GlobalVariantSummaryQuery,
) -> list[GlobalVariantSummary]:
    return query.apply(store.list())


@dataclass
class GlobalVariantSummaryView:
    """How screens and exports show a global variant summary."""

    code_text: str
    label: str
    country: str
    cost: str
    limit: str
    approved: str
    visible: str
    ceiling: str
    status_label: str


def to_global_variant_summary_view(item: GlobalVariantSummary) -> GlobalVariantSummaryView:
    return GlobalVariantSummaryView(
        code_text=truncate(item.code, 80),
        label=item.label,
        country=item.country,
        cost=format(item.cost, ".2f"),
        limit=str(item.limit),
        approved=f"{item.approved}",
        visible=f"{item.visible}",
        ceiling=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_global_variant_summary_views(items: list[GlobalVariantSummary]) -> list[GlobalVariantSummaryView]:
    views: list[GlobalVariantSummaryView] = []
    for item in items:
        views.append(to_global_variant_summary_view(item))
    return views


def sum_global_variant_summary_view(view: GlobalVariantSummaryView) -> float:
    parsed_cost = float(view.cost)
    parsed_limit = int(view.limit)
    parsed_ceiling = float(view.ceiling)
    return parsed_cost + float(parsed_limit) + parsed_ceiling


@dataclass
class GlobalVariantSummaryWorkflow:
    """Moves global variant summaries through their life cycle and keeps a journal of what it did."""

    store: GlobalVariantSummaryStore
    validator: GlobalVariantSummaryValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global variant summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalVariantSummaryStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global variant summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalVariantSummaryStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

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


def new_global_variant_summary_workflow(
    store: GlobalVariantSummaryStore,
    clock: Clock,
) -> GlobalVariantSummaryWorkflow:
    return GlobalVariantSummaryWorkflow(
        store=store,
        validator=default_global_variant_summary_validator(),
        clock=clock,
        journal=[],
    )


def global_variant_summary_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 74381.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 74381.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_global_variant_summary(score: float) -> str:
    """Names the band a global variant summary score falls in."""
    if score < 52.7:
        return "critical"
    if score < 64.3:
        return "ok"
    return "high"


def global_variant_summary_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def global_variant_summary_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.07
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
