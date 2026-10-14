"""Regional masking rule items: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class RegionalMaskingRuleItemStatus(StrEnum):
    """Where a regional masking rule item is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RegionalMaskingRuleItem:
    """One regional masking rule item, with what the planners need to act on it."""

    code: str
    label: str
    dataset_id: str
    window_days: int
    ends_at: int
    approved: bool
    country: str
    budget: float
    status: RegionalMaskingRuleItemStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalMaskingRuleItemStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RegionalMaskingRuleItemStatus) -> bool:
        match self.status:
            case RegionalMaskingRuleItemStatus.DRAFT:
                match next_:
                    case RegionalMaskingRuleItemStatus.PENDING | RegionalMaskingRuleItemStatus.CLOSED:
                        return True
                return False
            case RegionalMaskingRuleItemStatus.PENDING:
                match next_:
                    case RegionalMaskingRuleItemStatus.ACTIVE | RegionalMaskingRuleItemStatus.SUSPENDED:
                        return True
                return False
            case RegionalMaskingRuleItemStatus.ACTIVE:
                match next_:
                    case RegionalMaskingRuleItemStatus.SUSPENDED:
                        return True
                return False
            case RegionalMaskingRuleItemStatus.SUSPENDED:
                return next_ == RegionalMaskingRuleItemStatus.CLOSED
        return False

    def move_to(self, next_: RegionalMaskingRuleItemStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional masking rule item {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def effective_total(self) -> float:
        return round(float(self.window_days) * float(self.ends_at), 2)

    def copy(self) -> RegionalMaskingRuleItem:
        return RegionalMaskingRuleItem(
            code=self.code,
            label=self.label,
            dataset_id=self.dataset_id,
            window_days=self.window_days,
            ends_at=self.ends_at,
            approved=self.approved,
            country=self.country,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_regional_masking_rule_item(code: str, label: str) -> RegionalMaskingRuleItem:
    """Starts a regional masking rule item in status draft."""
    return RegionalMaskingRuleItem(
        code=code,
        label=label,
        dataset_id="",
        window_days=0,
        ends_at=0,
        approved=False,
        country="",
        budget=0.0,
        status=RegionalMaskingRuleItemStatus.DRAFT,
    )


class RegionalMaskingRuleItemRule(Protocol):
    """A rule a regional masking rule item must pass. Check returns its problems, or none."""

    def check(self, item: RegionalMaskingRuleItem) -> list[str]: ...


@dataclass
class RegionalMaskingRuleItemCountryLengthRule:
    max_length: int

    def check(self, item: RegionalMaskingRuleItem) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalMaskingRuleItemAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RegionalMaskingRuleItem) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is duplicated"]
        return []


@dataclass
class RegionalMaskingRuleItemRequiredCodeRule:
    message: str

    def check(self, item: RegionalMaskingRuleItem) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalMaskingRuleItemCodeLengthRule:
    max_length: int

    def check(self, item: RegionalMaskingRuleItem) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalMaskingRuleItemApprovedGuardRule:
    limit: int

    def check(self, item: RegionalMaskingRuleItem) -> list[str]:
        if item.approved and item.window_days > self.limit:
            return [f"window days {item.window_days} exceeds {self.limit} while approved"]
        return []


@dataclass
class RegionalMaskingRuleItemValidator:
    """Runs every rule of a regional masking rule item."""

    rules: list[RegionalMaskingRuleItemRule]

    def validate(self, item: RegionalMaskingRuleItem) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalMaskingRuleItem) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalMaskingRuleItem]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_masking_rule_item_validator() -> RegionalMaskingRuleItemValidator:
    return RegionalMaskingRuleItemValidator(
        rules=[RegionalMaskingRuleItemCountryLengthRule(max_length=255), RegionalMaskingRuleItemAllowedCodeRule(allowed=[]), RegionalMaskingRuleItemRequiredCodeRule(message="regional masking rule item needs a value"), RegionalMaskingRuleItemCodeLengthRule(max_length=255), RegionalMaskingRuleItemApprovedGuardRule(limit=255)],
    )


class RegionalMaskingRuleItemStore(Protocol):
    """Keeps regional masking rule items by code."""

    def find(self, code: str) -> RegionalMaskingRuleItem | None: ...

    def save(self, item: RegionalMaskingRuleItem) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalMaskingRuleItem]: ...


@dataclass
class MemoryRegionalMaskingRuleItemStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalMaskingRuleItem]
    order: list[str]

    def find(self, code: str) -> RegionalMaskingRuleItem | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalMaskingRuleItem) -> None:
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

    def list(self) -> list[RegionalMaskingRuleItem]:
        out: list[RegionalMaskingRuleItem] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_masking_rule_item_store() -> RegionalMaskingRuleItemStore:
    return MemoryRegionalMaskingRuleItemStore(items={}, order=[])


@dataclass
class CachedRegionalMaskingRuleItemStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalMaskingRuleItemStore
    entries: dict[str, RegionalMaskingRuleItem]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalMaskingRuleItem | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalMaskingRuleItem | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalMaskingRuleItem) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalMaskingRuleItem]:
        return self.inner.list()


def new_cached_regional_masking_rule_item_store(
    inner: MemoryRegionalMaskingRuleItemStore,
    ttl: int,
    clock: Clock,
) -> RegionalMaskingRuleItemStore:
    return CachedRegionalMaskingRuleItemStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalMaskingRuleItemQuery:
    """Selects regional masking rule items. Empty fields match all."""

    country: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalMaskingRuleItem) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalMaskingRuleItem]) -> list[RegionalMaskingRuleItem]:
        matched: list[RegionalMaskingRuleItem] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_masking_rule_items(
    store: RegionalMaskingRuleItemStore,
    query: RegionalMaskingRuleItemQuery,
) -> list[RegionalMaskingRuleItem]:
    return query.apply(store.list())


class RegionalMaskingRuleItemFactor(Protocol):
    """One step of the regional masking rule item calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalMaskingRuleItem, value: float) -> float: ...


@dataclass
class PercentRegionalMaskingRuleItemAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalMaskingRuleItem, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRegionalMaskingRuleItemAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalMaskingRuleItem, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedRegionalMaskingRuleItemAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalMaskingRuleItem, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CountryRegionalMaskingRuleItemAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: RegionalMaskingRuleItem, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RegionalMaskingRuleItemEngine:
    """Runs the regional masking rule item steps in order and keeps a trace of each."""

    steps: list[RegionalMaskingRuleItemFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RegionalMaskingRuleItem) -> float:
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

    def evaluate_all(self, items: list[RegionalMaskingRuleItem]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_regional_masking_rule_item_engine(flags: Registry) -> RegionalMaskingRuleItemEngine:
    return RegionalMaskingRuleItemEngine(
        steps=[PercentRegionalMaskingRuleItemAdjuster(percent=14.5), RoundingRegionalMaskingRuleItemAdjuster(step=0.1), FlaggedRegionalMaskingRuleItemAdjuster(flags=flags, flag="regional-masking-rule-item-seasonal", percent=-7.5), CountryRegionalMaskingRuleItemAdjuster(factors={"west": 0.96, "retail": 1.36, "south": 0.72})],
        trace=[],
        floor=0.9,
        ceiling=47445.5,
    )


@dataclass
class RegionalMaskingRuleItemView:
    """How screens and exports show a regional masking rule item."""

    code: str
    label: str
    dataset_id_text: str
    window_days: str
    ends_at: str
    approved: str
    country_text: str
    budget: str
    status_label: str


def to_regional_masking_rule_item_view(item: RegionalMaskingRuleItem) -> RegionalMaskingRuleItemView:
    return RegionalMaskingRuleItemView(
        code=truncate(item.code, 64),
        label=truncate(item.label, 40),
        dataset_id_text=item.dataset_id,
        window_days=str(item.window_days),
        ends_at=str(item.ends_at),
        approved=f"{item.approved}",
        country_text=item.country,
        budget=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_regional_masking_rule_item_views(items: list[RegionalMaskingRuleItem]) -> list[RegionalMaskingRuleItemView]:
    views: list[RegionalMaskingRuleItemView] = []
    for item in items:
        views.append(to_regional_masking_rule_item_view(item))
    return views


def sum_regional_masking_rule_item_view(view: RegionalMaskingRuleItemView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_ends_at = int(view.ends_at)
    parsed_budget = float(view.budget)
    return float(parsed_window_days) + float(parsed_ends_at) + parsed_budget


def classify_regional_masking_rule_item(score: float) -> str:
    """Names the band a regional masking rule item score falls in."""
    if score < 11.9:
        return "watch"
    if score < 39.6:
        return "low"
    if score < 44.7:
        return "ok"
    return "medium"


def regional_masking_rule_item_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def regional_masking_rule_item_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def regional_masking_rule_item_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 55253.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 55253.0:
            break
        spent += amount
        accepted += 1
    return accepted
