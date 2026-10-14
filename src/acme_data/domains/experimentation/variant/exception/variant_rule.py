"""Variant rules: the record, its stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class VariantRuleStatus(StrEnum):
    """Where a variant rule is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class VariantRule:
    """One variant rule, with what the planners need to act on it."""

    code: str
    label: str
    pinned: bool
    dataset_id: str
    ratio: float
    row_count: int
    status: VariantRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case VariantRuleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: VariantRuleStatus) -> bool:
        match self.status:
            case VariantRuleStatus.REQUESTED:
                return next_ == VariantRuleStatus.GRANTED or next_ == VariantRuleStatus.REVOKED
            case VariantRuleStatus.GRANTED:
                match next_:
                    case VariantRuleStatus.REVOKED | VariantRuleStatus.EXPIRED:
                        return True
                return False
            case VariantRuleStatus.REVOKED:
                match next_:
                    case VariantRuleStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: VariantRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"variant rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_total(self) -> float:
        return round(float(self.row_count) - self.ratio, 2)

    def copy(self) -> VariantRule:
        return VariantRule(
            code=self.code,
            label=self.label,
            pinned=self.pinned,
            dataset_id=self.dataset_id,
            ratio=self.ratio,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_variant_rule(code: str, label: str) -> VariantRule:
    """Starts a variant rule in status requested."""
    return VariantRule(
        code=code,
        label=label,
        pinned=False,
        dataset_id="",
        ratio=0.0,
        row_count=0,
        status=VariantRuleStatus.REQUESTED,
    )


class VariantRuleStore(Protocol):
    """Keeps variant rules by code."""

    def find(self, code: str) -> VariantRule | None: ...

    def save(self, item: VariantRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[VariantRule]: ...


@dataclass
class MemoryVariantRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, VariantRule]
    order: list[str]

    def find(self, code: str) -> VariantRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: VariantRule) -> None:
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

    def list(self) -> list[VariantRule]:
        out: list[VariantRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_variant_rule_store() -> VariantRuleStore:
    return MemoryVariantRuleStore(items={}, order=[])


@dataclass
class CachedVariantRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryVariantRuleStore
    entries: dict[str, VariantRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> VariantRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> VariantRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: VariantRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[VariantRule]:
        return self.inner.list()


def new_cached_variant_rule_store(inner: MemoryVariantRuleStore, ttl: int, clock: Clock) -> VariantRuleStore:
    return CachedVariantRuleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class VariantRuleQuery:
    """Selects variant rules. Empty fields match all."""

    label: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: VariantRule) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[VariantRule]) -> list[VariantRule]:
        matched: list[VariantRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_variant_rules(store: VariantRuleStore, query: VariantRuleQuery) -> list[VariantRule]:
    return query.apply(store.list())


@dataclass
class VariantRuleView:
    """How screens and exports show a variant rule."""

    code: str
    label_text: str
    pinned: str
    dataset_id_text: str
    ratio: str
    row_count_text: str
    status_label: str


def to_variant_rule_view(item: VariantRule) -> VariantRuleView:
    return VariantRuleView(
        code=truncate(item.code, 120),
        label_text=item.label,
        pinned=f"{item.pinned}",
        dataset_id_text=item.dataset_id,
        ratio=format(item.ratio, ".2f"),
        row_count_text=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_variant_rule_views(items: list[VariantRule]) -> list[VariantRuleView]:
    views: list[VariantRuleView] = []
    for item in items:
        views.append(to_variant_rule_view(item))
    return views


def sum_variant_rule_view(view: VariantRuleView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_row_count = int(view.row_count_text)
    return parsed_ratio + float(parsed_row_count)


def variant_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 29858.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 29858.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_variant_rule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("variant-rule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def variant_rule_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
