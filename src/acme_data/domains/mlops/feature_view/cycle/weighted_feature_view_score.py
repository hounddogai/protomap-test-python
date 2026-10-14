"""Weighted feature view scores: the record, its validation rules, stores, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.feature_view.batched_view_draft.default_feature_view_summary import (
    default_feature_view_summary_weight,
)
from acme_data.domains.mlops.feature_view.batched_view_draft.primary_feature_view_preference import (
    PrimaryFeatureViewPreference,
)
from acme_data.domains.mlops.rollback.legacy_rollback_draft.batched_rollback_draft import BatchedRollbackDraft
from acme_data.domains.mlops.rollback.legacy_rollback_draft.default_rollback_snapshot import (
    default_rollback_snapshot_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedFeatureViewScoreStatus(StrEnum):
    """Where a weighted feature view score is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class WeightedFeatureViewScore:
    """One weighted feature view score, with what the planners need to act on it."""

    code: str
    title: str
    segment: str
    expires_at: int
    quantity: int
    status: WeightedFeatureViewScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedFeatureViewScoreStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedFeatureViewScoreStatus) -> bool:
        match self.status:
            case WeightedFeatureViewScoreStatus.CREATED:
                match next_:
                    case WeightedFeatureViewScoreStatus.PUBLISHED | WeightedFeatureViewScoreStatus.RETIRED:
                        return True
                return False
            case WeightedFeatureViewScoreStatus.VALIDATED:
                return next_ == WeightedFeatureViewScoreStatus.PUBLISHED
            case WeightedFeatureViewScoreStatus.PUBLISHED:
                match next_:
                    case WeightedFeatureViewScoreStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedFeatureViewScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted feature view score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'weighted feature view score'} {self.code}"

    def weighted_volume(self) -> float:
        return round(float(self.expires_at) + float(self.quantity), 2)

    def copy(self) -> WeightedFeatureViewScore:
        return WeightedFeatureViewScore(
            code=self.code,
            title=self.title,
            segment=self.segment,
            expires_at=self.expires_at,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_weighted_feature_view_score(code: str, title: str) -> WeightedFeatureViewScore:
    """Starts a weighted feature view score in status created."""
    return WeightedFeatureViewScore(
        code=code,
        title=title,
        segment="",
        expires_at=0,
        quantity=0,
        status=WeightedFeatureViewScoreStatus.CREATED,
    )


class WeightedFeatureViewScoreRule(Protocol):
    """A rule a weighted feature view score must pass. Check returns its problems, or none."""

    def check(self, item: WeightedFeatureViewScore) -> list[str]: ...


@dataclass
class WeightedFeatureViewScoreAllowedTitleRule:
    allowed: list[str]

    def check(self, item: WeightedFeatureViewScore) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is missing"]
        return []


@dataclass
class WeightedFeatureViewScoreRequiredTitleRule:
    message: str

    def check(self, item: WeightedFeatureViewScore) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedFeatureViewScoreSegmentLengthRule:
    max_length: int

    def check(self, item: WeightedFeatureViewScore) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedFeatureViewScoreQuantityRangeRule:
    min: int
    max: int

    def check(self, item: WeightedFeatureViewScore) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class WeightedFeatureViewScoreRequiredCodeRule:
    message: str

    def check(self, item: WeightedFeatureViewScore) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedFeatureViewScoreValidator:
    """Runs every rule of a weighted feature view score."""

    rules: list[WeightedFeatureViewScoreRule]

    def validate(self, item: WeightedFeatureViewScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedFeatureViewScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedFeatureViewScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_feature_view_score_validator() -> WeightedFeatureViewScoreValidator:
    return WeightedFeatureViewScoreValidator(
        rules=[WeightedFeatureViewScoreAllowedTitleRule(allowed=["weighted"]), WeightedFeatureViewScoreRequiredTitleRule(message="weighted feature view score needs an entry"), WeightedFeatureViewScoreSegmentLengthRule(max_length=80), WeightedFeatureViewScoreQuantityRangeRule(min=86400, max=86400), WeightedFeatureViewScoreRequiredCodeRule(message="weighted feature view score needs a value")],
    )


class WeightedFeatureViewScoreStore(Protocol):
    """Keeps weighted feature view scores by code."""

    def find(self, code: str) -> WeightedFeatureViewScore | None: ...

    def save(self, item: WeightedFeatureViewScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedFeatureViewScore]: ...


@dataclass
class MemoryWeightedFeatureViewScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedFeatureViewScore]
    order: list[str]

    def find(self, code: str) -> WeightedFeatureViewScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedFeatureViewScore) -> None:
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

    def list(self) -> list[WeightedFeatureViewScore]:
        out: list[WeightedFeatureViewScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_feature_view_score_store() -> WeightedFeatureViewScoreStore:
    return MemoryWeightedFeatureViewScoreStore(items={}, order=[])


@dataclass
class CachedWeightedFeatureViewScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedFeatureViewScoreStore
    entries: dict[str, WeightedFeatureViewScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedFeatureViewScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedFeatureViewScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedFeatureViewScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedFeatureViewScore]:
        return self.inner.list()


def new_cached_weighted_feature_view_score_store(
    inner: MemoryWeightedFeatureViewScoreStore,
    ttl: int,
    clock: Clock,
) -> WeightedFeatureViewScoreStore:
    return CachedWeightedFeatureViewScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedFeatureViewScoreQuery:
    """Selects weighted feature view scores. Empty fields match all."""

    segment: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedFeatureViewScore) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedFeatureViewScore]) -> list[WeightedFeatureViewScore]:
        matched: list[WeightedFeatureViewScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_feature_view_scores(
    store: WeightedFeatureViewScoreStore,
    query: WeightedFeatureViewScoreQuery,
) -> list[WeightedFeatureViewScore]:
    return query.apply(store.list())


@dataclass
class WeightedFeatureViewScoreReport:
    """Totals of weighted feature view scores by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_weighted_feature_view_score_report(
    title: str,
    items: list[WeightedFeatureViewScore],
    clock: Clock,
) -> WeightedFeatureViewScoreReport:
    groups: dict[str, list[WeightedFeatureViewScore]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedFeatureViewScore] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_volume()), 2)
        counts[key] = len(members)
    return WeightedFeatureViewScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def weighted_feature_view_score_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def normalize_weighted_feature_view_score_code(code: str) -> str:
    """Puts a weighted feature view score code in its canonical WFVS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WFVS-"):
        return clean
    return f"WFVS-{clean.replace(' ', '-')}"


def summarize_batched_rollback_drafts_for_score(items: list[BatchedRollbackDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_weighted_feature_view_scores_from_draft(
    items: list[BatchedRollbackDraft],
) -> list[WeightedFeatureViewScore]:
    out: list[WeightedFeatureViewScore] = []
    for item in items:
        derived = new_weighted_feature_view_score(item.code + "-plan", item.label())
        out.append(derived)
    return out


def reconcile_weighted_feature_view_score(item: WeightedFeatureViewScore) -> float:
    return default_rollback_snapshot_weight(4, True)


def summarize_primary_feature_view_preferences_for_score(
    items: list[PrimaryFeatureViewPreference],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_weighted_feature_view_scores_from_preference(
    items: list[PrimaryFeatureViewPreference],
) -> list[WeightedFeatureViewScore]:
    out: list[WeightedFeatureViewScore] = []
    for item in items:
        derived = new_weighted_feature_view_score(item.code + "-draft", item.label())
        out.append(derived)
    return out


def rank_weighted_feature_view_score(item: WeightedFeatureViewScore) -> float:
    return default_feature_view_summary_weight(6, True)
