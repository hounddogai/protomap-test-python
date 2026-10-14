"""Legacy query cost groups: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize, truncate


class LegacyQueryCostGroupStatus(StrEnum):
    """Where a legacy query cost group is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LegacyQueryCostGroup:
    """A legacy query cost group as the query cost team keeps it."""

    code: str
    label: str
    expires_at: int
    model_id: str
    amount: float
    retries: int
    status: LegacyQueryCostGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyQueryCostGroupStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LegacyQueryCostGroupStatus) -> bool:
        match self.status:
            case LegacyQueryCostGroupStatus.DRAFT:
                match next_:
                    case LegacyQueryCostGroupStatus.SUSPENDED | LegacyQueryCostGroupStatus.CLOSED:
                        return True
                return False
            case LegacyQueryCostGroupStatus.PENDING:
                match next_:
                    case LegacyQueryCostGroupStatus.ACTIVE | LegacyQueryCostGroupStatus.CLOSED:
                        return True
                return False
            case LegacyQueryCostGroupStatus.ACTIVE:
                match next_:
                    case LegacyQueryCostGroupStatus.CLOSED:
                        return True
                return False
            case LegacyQueryCostGroupStatus.SUSPENDED:
                match next_:
                    case LegacyQueryCostGroupStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyQueryCostGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy query cost group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{'legacy query cost group'} {self.code}"

    def adjusted_load(self) -> float:
        return round(float(self.retries) - self.amount, 2)

    def copy(self) -> LegacyQueryCostGroup:
        return LegacyQueryCostGroup(
            code=self.code,
            label=self.label,
            expires_at=self.expires_at,
            model_id=self.model_id,
            amount=self.amount,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_legacy_query_cost_group(code: str, label: str) -> LegacyQueryCostGroup:
    """Starts a legacy query cost group in status draft."""
    return LegacyQueryCostGroup(
        code=code,
        label=label,
        expires_at=0,
        model_id="",
        amount=0.0,
        retries=0,
        status=LegacyQueryCostGroupStatus.DRAFT,
    )


class LegacyQueryCostGroupRule(Protocol):
    """A rule a legacy query cost group must pass. Check returns its problems, or none."""

    def check(self, item: LegacyQueryCostGroup) -> list[str]: ...


@dataclass
class LegacyQueryCostGroupAmountRangeRule:
    min: float
    max: float

    def check(self, item: LegacyQueryCostGroup) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyQueryCostGroupAllowedModelIdRule:
    allowed: list[str]

    def check(self, item: LegacyQueryCostGroup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.model_id) in self.allowed:
            return [f"model id {item.model_id} is below minimum"]
        return []


@dataclass
class LegacyQueryCostGroupRequiredModelIdRule:
    message: str

    def check(self, item: LegacyQueryCostGroup) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyQueryCostGroupExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: LegacyQueryCostGroup) -> list[str]:
        value = item.expires_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"expires at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"expires at {value} is above {self.max}")
        return problems


@dataclass
class LegacyQueryCostGroupValidator:
    """Runs every rule of a legacy query cost group."""

    rules: list[LegacyQueryCostGroupRule]

    def validate(self, item: LegacyQueryCostGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyQueryCostGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyQueryCostGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_query_cost_group_validator() -> LegacyQueryCostGroupValidator:
    return LegacyQueryCostGroupValidator(
        rules=[LegacyQueryCostGroupAmountRangeRule(min=0.8, max=653.4), LegacyQueryCostGroupAllowedModelIdRule(allowed=["capped", "legacy", "capped"]), LegacyQueryCostGroupRequiredModelIdRule(message="legacy query cost group needs a value"), LegacyQueryCostGroupExpiresAtRangeRule(min=80, max=255)],
    )


class LegacyQueryCostGroupStore(Protocol):
    """Keeps legacy query cost groups by code."""

    def find(self, code: str) -> LegacyQueryCostGroup | None: ...

    def save(self, item: LegacyQueryCostGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyQueryCostGroup]: ...


@dataclass
class MemoryLegacyQueryCostGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyQueryCostGroup]
    order: list[str]

    def find(self, code: str) -> LegacyQueryCostGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyQueryCostGroup) -> None:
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

    def list(self) -> list[LegacyQueryCostGroup]:
        out: list[LegacyQueryCostGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_query_cost_group_store() -> LegacyQueryCostGroupStore:
    return MemoryLegacyQueryCostGroupStore(items={}, order=[])


@dataclass
class CachedLegacyQueryCostGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyQueryCostGroupStore
    entries: dict[str, LegacyQueryCostGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyQueryCostGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyQueryCostGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyQueryCostGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyQueryCostGroup]:
        return self.inner.list()


def new_cached_legacy_query_cost_group_store(
    inner: MemoryLegacyQueryCostGroupStore,
    ttl: int,
    clock: Clock,
) -> LegacyQueryCostGroupStore:
    return CachedLegacyQueryCostGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyQueryCostGroupQuery:
    """Selects legacy query cost groups. Empty fields match all."""

    label: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyQueryCostGroup) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyQueryCostGroup]) -> list[LegacyQueryCostGroup]:
        matched: list[LegacyQueryCostGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_query_cost_groups(
    store: LegacyQueryCostGroupStore,
    query: LegacyQueryCostGroupQuery,
) -> list[LegacyQueryCostGroup]:
    return query.apply(store.list())


@dataclass
class LegacyQueryCostGroupView:
    """How screens and exports show a legacy query cost group."""

    code: str
    label: str
    expires_at_text: str
    model_id_text: str
    amount_text: str
    retries_text: str
    status_label: str


def to_legacy_query_cost_group_view(item: LegacyQueryCostGroup) -> LegacyQueryCostGroupView:
    return LegacyQueryCostGroupView(
        code=item.code,
        label=truncate(item.label, 80),
        expires_at_text=str(item.expires_at),
        model_id_text=item.model_id,
        amount_text=format(item.amount, ".2f"),
        retries_text=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_query_cost_group_views(items: list[LegacyQueryCostGroup]) -> list[LegacyQueryCostGroupView]:
    views: list[LegacyQueryCostGroupView] = []
    for item in items:
        views.append(to_legacy_query_cost_group_view(item))
    return views


def sum_legacy_query_cost_group_view(view: LegacyQueryCostGroupView) -> float:
    parsed_expires_at = int(view.expires_at_text)
    parsed_amount = float(view.amount_text)
    parsed_retries = int(view.retries_text)
    return float(parsed_expires_at) + parsed_amount + float(parsed_retries)


def normalize_legacy_query_cost_group_code(code: str) -> str:
    """Puts a legacy query cost group code in its canonical LQCG- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LQCG-"):
        return clean
    return f"LQCG-{clean.replace(' ', '-')}"


def legacy_query_cost_group_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400
