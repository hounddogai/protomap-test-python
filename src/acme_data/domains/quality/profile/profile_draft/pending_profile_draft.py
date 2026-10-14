"""Pending profile drafts: the record, its validation rules, stores, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.expectation.expectation_window.global_expectation_window import (
    normalize_global_expectation_window_code,
)
from acme_data.domains.quality.expectation.expectation_window.pending_expectation_target import (
    PendingExpectationTarget,
)
from acme_data.domains.quality.rule_set.entry.global_rule_set_entry import global_rule_set_entry_bucket
from acme_data.domains.quality.rule_set.entry.pending_rule_set_tier import PendingRuleSetTier
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PendingProfileDraftStatus(StrEnum):
    """Where a pending profile draft is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PendingProfileDraft:
    """A pending profile draft as the profile team keeps it."""

    code: str
    title: str
    category: str
    channel: str
    ceiling: float
    starts_at: int
    row_count: int
    ratio: float
    attempts: int
    weight: float
    retries: int
    status: PendingProfileDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingProfileDraftStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PendingProfileDraftStatus) -> bool:
        match self.status:
            case PendingProfileDraftStatus.OPEN:
                match next_:
                    case PendingProfileDraftStatus.IN_REVIEW | PendingProfileDraftStatus.ARCHIVED:
                        return True
                return False
            case PendingProfileDraftStatus.IN_REVIEW:
                match next_:
                    case PendingProfileDraftStatus.ARCHIVED:
                        return True
                return False
            case PendingProfileDraftStatus.RESOLVED:
                return next_ == PendingProfileDraftStatus.ARCHIVED
            case PendingProfileDraftStatus.REOPENED:
                return next_ == PendingProfileDraftStatus.ARCHIVED
        return False

    def move_to(self, next_: PendingProfileDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending profile draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_load(self) -> float:
        return round(float(self.row_count) * float(self.retries), 2)

    def copy(self) -> PendingProfileDraft:
        return PendingProfileDraft(
            code=self.code,
            title=self.title,
            category=self.category,
            channel=self.channel,
            ceiling=self.ceiling,
            starts_at=self.starts_at,
            row_count=self.row_count,
            ratio=self.ratio,
            attempts=self.attempts,
            weight=self.weight,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_pending_profile_draft(code: str, title: str) -> PendingProfileDraft:
    """Starts a pending profile draft in status open."""
    return PendingProfileDraft(
        code=code,
        title=title,
        category="",
        channel="",
        ceiling=0.0,
        starts_at=0,
        row_count=0,
        ratio=0.0,
        attempts=0,
        weight=0.0,
        retries=0,
        status=PendingProfileDraftStatus.OPEN,
    )


class PendingProfileDraftRule(Protocol):
    """A rule a pending profile draft must pass. Check returns its problems, or none."""

    def check(self, item: PendingProfileDraft) -> list[str]: ...


@dataclass
class PendingProfileDraftCodePrefixRule:
    prefix: str

    def check(self, item: PendingProfileDraft) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingProfileDraftRequiredCategoryRule:
    message: str

    def check(self, item: PendingProfileDraft) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingProfileDraftCategoryLengthRule:
    max_length: int

    def check(self, item: PendingProfileDraft) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingProfileDraftCeilingRangeRule:
    min: float
    max: float

    def check(self, item: PendingProfileDraft) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class PendingProfileDraftRequiredCodeRule:
    message: str

    def check(self, item: PendingProfileDraft) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingProfileDraftValidator:
    """Runs every rule of a pending profile draft."""

    rules: list[PendingProfileDraftRule]

    def validate(self, item: PendingProfileDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingProfileDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingProfileDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_profile_draft_validator() -> PendingProfileDraftValidator:
    return PendingProfileDraftValidator(
        rules=[PendingProfileDraftCodePrefixRule(prefix="OPS"), PendingProfileDraftRequiredCategoryRule(message="pending profile draft needs an entry"), PendingProfileDraftCategoryLengthRule(max_length=3600), PendingProfileDraftCeilingRangeRule(min=0.8, max=880.2), PendingProfileDraftRequiredCodeRule(message="pending profile draft needs a value")],
    )


class PendingProfileDraftStore(Protocol):
    """Keeps pending profile drafts by code."""

    def find(self, code: str) -> PendingProfileDraft | None: ...

    def save(self, item: PendingProfileDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingProfileDraft]: ...


@dataclass
class MemoryPendingProfileDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingProfileDraft]
    order: list[str]

    def find(self, code: str) -> PendingProfileDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingProfileDraft) -> None:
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

    def list(self) -> list[PendingProfileDraft]:
        out: list[PendingProfileDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_profile_draft_store() -> PendingProfileDraftStore:
    return MemoryPendingProfileDraftStore(items={}, order=[])


@dataclass
class CachedPendingProfileDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingProfileDraftStore
    entries: dict[str, PendingProfileDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingProfileDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingProfileDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingProfileDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingProfileDraft]:
        return self.inner.list()


def new_cached_pending_profile_draft_store(
    inner: MemoryPendingProfileDraftStore,
    ttl: int,
    clock: Clock,
) -> PendingProfileDraftStore:
    return CachedPendingProfileDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingProfileDraftQuery:
    """Selects pending profile drafts. Empty fields match all."""

    category: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingProfileDraft) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingProfileDraft]) -> list[PendingProfileDraft]:
        matched: list[PendingProfileDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_profile_drafts(
    store: PendingProfileDraftStore,
    query: PendingProfileDraftQuery,
) -> list[PendingProfileDraft]:
    return query.apply(store.list())


class PendingProfileDraftModifier(Protocol):
    """One step of the pending profile draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingProfileDraft, value: float) -> float: ...


@dataclass
class PendingProfileDraftRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ratio times {self.weight}"

    def adjust(self, item: PendingProfileDraft, value: float) -> float:
        return value + item.ratio * self.weight


@dataclass
class CapPendingProfileDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingProfileDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumPendingProfileDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingProfileDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedPendingProfileDraftAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingProfileDraft, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredPendingProfileDraftAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingProfileDraft, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentPendingProfileDraftAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingProfileDraft, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PendingProfileDraftEngine:
    """Runs the pending profile draft steps in order and keeps a trace of each."""

    steps: list[PendingProfileDraftModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PendingProfileDraft) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingProfileDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_pending_profile_draft_engine(flags: Registry) -> PendingProfileDraftEngine:
    return PendingProfileDraftEngine(
        steps=[PendingProfileDraftRatioOffsetAdjuster(weight=1.15), CapPendingProfileDraftAdjuster(cap=11597.0), MinimumPendingProfileDraftAdjuster(minimum=33.6), FlaggedPendingProfileDraftAdjuster(flags=flags, flag="pending-profile-draft-primary", percent=-8.0), TieredPendingProfileDraftAdjuster(bounds=[560.0, 1391.0, 1631.0], rates=[1.18, 0.9, 0.92]), PercentPendingProfileDraftAdjuster(percent=2.7)],
        trace=[],
        floor=2.5,
        ceiling=25323.5,
    )


@dataclass
class PendingProfileDraftView:
    """How screens and exports show a pending profile draft."""

    code: str
    title: str
    category: str
    channel: str
    ceiling: str
    starts_at: str
    row_count: str
    ratio: str
    attempts: str
    weight_text: str
    retries_text: str
    status_label: str


def to_pending_profile_draft_view(item: PendingProfileDraft) -> PendingProfileDraftView:
    return PendingProfileDraftView(
        code=item.code,
        title=truncate(item.title, 80),
        category=item.category,
        channel=item.channel,
        ceiling=format(item.ceiling, ".2f"),
        starts_at=str(item.starts_at),
        row_count=str(item.row_count),
        ratio=format(item.ratio, ".2f"),
        attempts=str(item.attempts),
        weight_text=format(item.weight, ".2f"),
        retries_text=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_pending_profile_draft_views(items: list[PendingProfileDraft]) -> list[PendingProfileDraftView]:
    views: list[PendingProfileDraftView] = []
    for item in items:
        views.append(to_pending_profile_draft_view(item))
    return views


def sum_pending_profile_draft_view(view: PendingProfileDraftView) -> float:
    parsed_ceiling = float(view.ceiling)
    parsed_starts_at = int(view.starts_at)
    parsed_row_count = int(view.row_count)
    return parsed_ceiling + float(parsed_starts_at) + float(parsed_row_count)


@dataclass
class PendingProfileDraftReport:
    """Totals of pending profile drafts by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_pending_profile_draft_report(
    title: str,
    items: list[PendingProfileDraft],
    clock: Clock,
) -> PendingProfileDraftReport:
    groups: dict[str, list[PendingProfileDraft]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PendingProfileDraft] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return PendingProfileDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_pending_profile_draft(score: float) -> str:
    """Names the band a pending profile draft score falls in."""
    if score < 3.2:
        return "elevated"
    if score < 15.1:
        return "minimal"
    if score < 96.6:
        return "medium"
    return "low"


def pending_profile_draft_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_pending_rule_set_tiers_for_draft(items: list[PendingRuleSetTier]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_pending_profile_drafts_from_tier(items: list[PendingRuleSetTier]) -> list[PendingProfileDraft]:
    out: list[PendingProfileDraft] = []
    for item in items:
        derived = new_pending_profile_draft(item.code + "-plan", item.label())
        out.append(derived)
    return out


def estimate_pending_profile_draft(item: PendingProfileDraft) -> str:
    return global_rule_set_entry_bucket(item.projected_load())


def summarize_pending_expectation_targets_for_draft(items: list[PendingExpectationTarget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_pending_profile_drafts_from_target(items: list[PendingExpectationTarget]) -> list[PendingProfileDraft]:
    out: list[PendingProfileDraft] = []
    for item in items:
        derived = new_pending_profile_draft(item.code + "-copy", item.label())
        out.append(derived)
    return out


def rank_pending_profile_draft(item: PendingProfileDraft) -> str:
    return normalize_global_expectation_window_code(item.code)
