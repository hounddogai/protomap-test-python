"""Rule set summaries: the record, its stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize


class RuleSetSummaryStatus(StrEnum):
    """Where a rule set summary is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RuleSetSummary:
    """A rule set summary as the rule set team keeps it."""

    code: str
    label: str
    column: str
    feature_name: str
    window_days: int
    category: str
    duration_minutes: int
    revision: int
    source: str
    batch_size: int
    status: RuleSetSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RuleSetSummaryStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RuleSetSummaryStatus) -> bool:
        match self.status:
            case RuleSetSummaryStatus.PROPOSED:
                match next_:
                    case RuleSetSummaryStatus.WITHDRAWN:
                        return True
                return False
            case RuleSetSummaryStatus.APPROVED:
                match next_:
                    case RuleSetSummaryStatus.WITHDRAWN:
                        return True
                return False
            case RuleSetSummaryStatus.REJECTED:
                return next_ == RuleSetSummaryStatus.WITHDRAWN
        return False

    def move_to(self, next_: RuleSetSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rule set summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def effective_load(self) -> float:
        return round(float(self.window_days) + float(self.revision), 2)

    def copy(self) -> RuleSetSummary:
        return RuleSetSummary(
            code=self.code,
            label=self.label,
            column=self.column,
            feature_name=self.feature_name,
            window_days=self.window_days,
            category=self.category,
            duration_minutes=self.duration_minutes,
            revision=self.revision,
            source=self.source,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_rule_set_summary(code: str, label: str) -> RuleSetSummary:
    """Starts a rule set summary in status proposed."""
    return RuleSetSummary(
        code=code,
        label=label,
        column="",
        feature_name="",
        window_days=0,
        category="",
        duration_minutes=0,
        revision=0,
        source="",
        batch_size=0,
        status=RuleSetSummaryStatus.PROPOSED,
    )


class RuleSetSummaryStore(Protocol):
    """Keeps rule set summaries by code."""

    def find(self, code: str) -> RuleSetSummary | None: ...

    def save(self, item: RuleSetSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RuleSetSummary]: ...


@dataclass
class MemoryRuleSetSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RuleSetSummary]
    order: list[str]

    def find(self, code: str) -> RuleSetSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RuleSetSummary) -> None:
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

    def list(self) -> list[RuleSetSummary]:
        out: list[RuleSetSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rule_set_summary_store() -> RuleSetSummaryStore:
    return MemoryRuleSetSummaryStore(items={}, order=[])


@dataclass
class CachedRuleSetSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRuleSetSummaryStore
    entries: dict[str, RuleSetSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RuleSetSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RuleSetSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RuleSetSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RuleSetSummary]:
        return self.inner.list()


def new_cached_rule_set_summary_store(
    inner: MemoryRuleSetSummaryStore,
    ttl: int,
    clock: Clock,
) -> RuleSetSummaryStore:
    return CachedRuleSetSummaryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RuleSetSummaryQuery:
    """Selects rule set summaries. Empty fields match all."""

    category: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: RuleSetSummary) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RuleSetSummary]) -> list[RuleSetSummary]:
        matched: list[RuleSetSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rule_set_summaries(store: RuleSetSummaryStore, query: RuleSetSummaryQuery) -> list[RuleSetSummary]:
    return query.apply(store.list())


def rule_set_summary_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 23768.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 23768.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_rule_set_summary_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
