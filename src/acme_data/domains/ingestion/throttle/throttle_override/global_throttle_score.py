"""Global throttle scores: the record, its validation rules, stores, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.backfill.reservation.regional_backfill_reservation import (
    RegionalBackfillReservation,
    regional_backfill_reservation_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlobalThrottleScoreStatus(StrEnum):
    """Where a global throttle score is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class GlobalThrottleScore:
    """A global throttle score. Its code is unique within a tenant."""

    code: str
    label: str
    freshness_hours: int
    visible: bool
    starts_at: int
    status: GlobalThrottleScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalThrottleScoreStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalThrottleScoreStatus) -> bool:
        match self.status:
            case GlobalThrottleScoreStatus.CREATED:
                return next_ == GlobalThrottleScoreStatus.RETIRED
            case GlobalThrottleScoreStatus.VALIDATED:
                match next_:
                    case GlobalThrottleScoreStatus.RETIRED:
                        return True
                return False
            case GlobalThrottleScoreStatus.PUBLISHED:
                return next_ == GlobalThrottleScoreStatus.RETIRED
        return False

    def move_to(self, next_: GlobalThrottleScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global throttle score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{'global throttle score'} {self.code}"

    def weighted_value(self) -> float:
        return round(float(self.freshness_hours) + float(self.starts_at), 2)

    def copy(self) -> GlobalThrottleScore:
        return GlobalThrottleScore(
            code=self.code,
            label=self.label,
            freshness_hours=self.freshness_hours,
            visible=self.visible,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_global_throttle_score(code: str, label: str) -> GlobalThrottleScore:
    """Starts a global throttle score in status created."""
    return GlobalThrottleScore(
        code=code,
        label=label,
        freshness_hours=0,
        visible=False,
        starts_at=0,
        status=GlobalThrottleScoreStatus.CREATED,
    )


class GlobalThrottleScoreRule(Protocol):
    """A rule a global throttle score must pass. Check returns its problems, or none."""

    def check(self, item: GlobalThrottleScore) -> list[str]: ...


@dataclass
class GlobalThrottleScoreCodePrefixRule:
    prefix: str

    def check(self, item: GlobalThrottleScore) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalThrottleScoreCodeLengthRule:
    max_length: int

    def check(self, item: GlobalThrottleScore) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalThrottleScoreFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: GlobalThrottleScore) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class GlobalThrottleScoreLabelLengthRule:
    max_length: int

    def check(self, item: GlobalThrottleScore) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalThrottleScoreValidator:
    """Runs every rule of a global throttle score."""

    rules: list[GlobalThrottleScoreRule]

    def validate(self, item: GlobalThrottleScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalThrottleScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalThrottleScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_throttle_score_validator() -> GlobalThrottleScoreValidator:
    return GlobalThrottleScoreValidator(
        rules=[GlobalThrottleScoreCodePrefixRule(prefix="OPS"), GlobalThrottleScoreCodeLengthRule(max_length=1000), GlobalThrottleScoreFreshnessHoursRangeRule(min=80, max=1000), GlobalThrottleScoreLabelLengthRule(max_length=86400)],
    )


class GlobalThrottleScoreStore(Protocol):
    """Keeps global throttle scores by code."""

    def find(self, code: str) -> GlobalThrottleScore | None: ...

    def save(self, item: GlobalThrottleScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalThrottleScore]: ...


@dataclass
class MemoryGlobalThrottleScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalThrottleScore]
    order: list[str]

    def find(self, code: str) -> GlobalThrottleScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalThrottleScore) -> None:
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

    def list(self) -> list[GlobalThrottleScore]:
        out: list[GlobalThrottleScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_throttle_score_store() -> GlobalThrottleScoreStore:
    return MemoryGlobalThrottleScoreStore(items={}, order=[])


@dataclass
class CachedGlobalThrottleScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalThrottleScoreStore
    entries: dict[str, GlobalThrottleScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalThrottleScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalThrottleScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalThrottleScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalThrottleScore]:
        return self.inner.list()


def new_cached_global_throttle_score_store(
    inner: MemoryGlobalThrottleScoreStore,
    ttl: int,
    clock: Clock,
) -> GlobalThrottleScoreStore:
    return CachedGlobalThrottleScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalThrottleScoreQuery:
    """Selects global throttle scores. Empty fields match all."""

    label: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalThrottleScore) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalThrottleScore]) -> list[GlobalThrottleScore]:
        matched: list[GlobalThrottleScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_throttle_scores(
    store: GlobalThrottleScoreStore,
    query: GlobalThrottleScoreQuery,
) -> list[GlobalThrottleScore]:
    return query.apply(store.list())


@dataclass
class GlobalThrottleScoreView:
    """How screens and exports show a global throttle score."""

    code: str
    label_text: str
    freshness_hours: str
    visible: str
    starts_at_text: str
    status_label: str


def to_global_throttle_score_view(item: GlobalThrottleScore) -> GlobalThrottleScoreView:
    return GlobalThrottleScoreView(
        code=item.code,
        label_text=truncate(item.label, 40),
        freshness_hours=str(item.freshness_hours),
        visible=f"{item.visible}",
        starts_at_text=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_global_throttle_score_views(items: list[GlobalThrottleScore]) -> list[GlobalThrottleScoreView]:
    views: list[GlobalThrottleScoreView] = []
    for item in items:
        views.append(to_global_throttle_score_view(item))
    return views


def sum_global_throttle_score_view(view: GlobalThrottleScoreView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_starts_at = int(view.starts_at_text)
    return float(parsed_freshness_hours) + float(parsed_starts_at)


@dataclass
class GlobalThrottleScoreReport:
    """Totals of global throttle scores by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_global_throttle_score_report(
    title: str,
    items: list[GlobalThrottleScore],
    clock: Clock,
) -> GlobalThrottleScoreReport:
    groups: dict[str, list[GlobalThrottleScore]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlobalThrottleScore] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return GlobalThrottleScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_global_throttle_score_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def global_throttle_score_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.58
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def global_throttle_score_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def global_throttle_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 31131.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 31131.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_regional_backfill_reservations_for_score(
    items: list[RegionalBackfillReservation],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_global_throttle_scores_from_reservation(
    items: list[RegionalBackfillReservation],
) -> list[GlobalThrottleScore]:
    out: list[GlobalThrottleScore] = []
    for item in items:
        derived = new_global_throttle_score(item.code + "-next", item.label())
        out.append(derived)
    return out


def merge_global_throttle_score(item: GlobalThrottleScore) -> str:
    return regional_backfill_reservation_bucket(item.weighted_value())
