"""Capped steward reviews: the record, its validation rules, stores, reports, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.tag_policy.adaptive_policy_mapping.rolling_tag_policy_mapping import (
    rolling_tag_policy_mapping_bucket,
)
from acme_data.domains.catalogops.tag_policy.adaptive_policy_mapping.tiered_tag_policy_allocation import (
    TieredTagPolicyAllocation,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedStewardReviewStatus(StrEnum):
    """Where a capped steward review is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class CappedStewardReview:
    """One capped steward review, with what the planners need to act on it."""

    code: str
    label: str
    country: str
    visible: bool
    floor_value: float
    locale: str
    margin: float
    model_id: str
    status: CappedStewardReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedStewardReviewStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: CappedStewardReviewStatus) -> bool:
        match self.status:
            case CappedStewardReviewStatus.PLANNED:
                return next_ == CappedStewardReviewStatus.SCHEDULED
            case CappedStewardReviewStatus.SCHEDULED:
                match next_:
                    case CappedStewardReviewStatus.IN_PROGRESS | CappedStewardReviewStatus.CANCELLED:
                        return True
                return False
            case CappedStewardReviewStatus.IN_PROGRESS:
                match next_:
                    case CappedStewardReviewStatus.COMPLETED | CappedStewardReviewStatus.CANCELLED:
                        return True
                return False
            case CappedStewardReviewStatus.COMPLETED:
                return next_ == CappedStewardReviewStatus.CANCELLED
        return False

    def move_to(self, next_: CappedStewardReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped steward review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_total(self) -> float:
        return round(self.floor_value * self.margin, 2)

    def copy(self) -> CappedStewardReview:
        return CappedStewardReview(
            code=self.code,
            label=self.label,
            country=self.country,
            visible=self.visible,
            floor_value=self.floor_value,
            locale=self.locale,
            margin=self.margin,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_capped_steward_review(code: str, label: str) -> CappedStewardReview:
    """Starts a capped steward review in status planned."""
    return CappedStewardReview(
        code=code,
        label=label,
        country="",
        visible=False,
        floor_value=0.0,
        locale="",
        margin=0.0,
        model_id="",
        status=CappedStewardReviewStatus.PLANNED,
    )


class CappedStewardReviewRule(Protocol):
    """A rule a capped steward review must pass. Check returns its problems, or none."""

    def check(self, item: CappedStewardReview) -> list[str]: ...


@dataclass
class CappedStewardReviewCodePrefixRule:
    prefix: str

    def check(self, item: CappedStewardReview) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedStewardReviewRequiredCodeRule:
    message: str

    def check(self, item: CappedStewardReview) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedStewardReviewVisibleGuardRule:
    limit: float

    def check(self, item: CappedStewardReview) -> list[str]:
        if item.visible and item.floor_value > self.limit:
            return [f"floor value {item.floor_value} exceeds {self.limit} while visible"]
        return []


@dataclass
class CappedStewardReviewValidator:
    """Runs every rule of a capped steward review."""

    rules: list[CappedStewardReviewRule]

    def validate(self, item: CappedStewardReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedStewardReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedStewardReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_steward_review_validator() -> CappedStewardReviewValidator:
    return CappedStewardReviewValidator(
        rules=[CappedStewardReviewCodePrefixRule(prefix="OPS"), CappedStewardReviewRequiredCodeRule(message="capped steward review needs an entry"), CappedStewardReviewVisibleGuardRule(limit=1.3)],
    )


class CappedStewardReviewStore(Protocol):
    """Keeps capped steward reviews by code."""

    def find(self, code: str) -> CappedStewardReview | None: ...

    def save(self, item: CappedStewardReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedStewardReview]: ...


@dataclass
class MemoryCappedStewardReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedStewardReview]
    order: list[str]

    def find(self, code: str) -> CappedStewardReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedStewardReview) -> None:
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

    def list(self) -> list[CappedStewardReview]:
        out: list[CappedStewardReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_steward_review_store() -> CappedStewardReviewStore:
    return MemoryCappedStewardReviewStore(items={}, order=[])


@dataclass
class CachedCappedStewardReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedStewardReviewStore
    entries: dict[str, CappedStewardReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedStewardReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedStewardReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedStewardReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedStewardReview]:
        return self.inner.list()


def new_cached_capped_steward_review_store(
    inner: MemoryCappedStewardReviewStore,
    ttl: int,
    clock: Clock,
) -> CappedStewardReviewStore:
    return CachedCappedStewardReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedStewardReviewQuery:
    """Selects capped steward reviews. Empty fields match all."""

    country: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedStewardReview) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedStewardReview]) -> list[CappedStewardReview]:
        matched: list[CappedStewardReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_steward_reviews(
    store: CappedStewardReviewStore,
    query: CappedStewardReviewQuery,
) -> list[CappedStewardReview]:
    return query.apply(store.list())


@dataclass
class CappedStewardReviewReport:
    """Totals of capped steward reviews by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_capped_steward_review_report(
    title: str,
    items: list[CappedStewardReview],
    clock: Clock,
) -> CappedStewardReviewReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return CappedStewardReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CappedStewardReviewManager:
    """Moves capped steward reviews through their life cycle and keeps a journal of what it did."""

    store: CappedStewardReviewStore
    validator: CappedStewardReviewValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped steward review {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedStewardReviewStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped steward review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedStewardReviewStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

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


def new_capped_steward_review_manager(store: CappedStewardReviewStore, clock: Clock) -> CappedStewardReviewManager:
    return CappedStewardReviewManager(
        store=store,
        validator=default_capped_steward_review_validator(),
        clock=clock,
        journal=[],
    )


def capped_steward_review_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.37
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def capped_steward_review_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def summarize_tiered_tag_policy_allocations_for_review(items: list[TieredTagPolicyAllocation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_capped_steward_reviews_from_allocation(
    items: list[TieredTagPolicyAllocation],
) -> list[CappedStewardReview]:
    out: list[CappedStewardReview] = []
    for item in items:
        derived = new_capped_steward_review(item.code + "-next", item.label())
        out.append(derived)
    return out


def score_capped_steward_review(item: CappedStewardReview) -> str:
    return rolling_tag_policy_mapping_bucket(item.projected_total())
