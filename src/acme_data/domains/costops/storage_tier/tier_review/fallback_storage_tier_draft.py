"""Fallback storage tier drafts: the record, its validation rules, stores, calculation, views, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.idle_cluster.request.scheduled_idle_cluster_override import (
    ScheduledIdleClusterOverride,
    normalize_scheduled_idle_cluster_override_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class FallbackStorageTierDraftStatus(StrEnum):
    """Where a fallback storage tier draft is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class FallbackStorageTierDraft:
    """One fallback storage tier draft, with what the planners need to act on it."""

    code: str
    title: str
    minimum: float
    locale: str
    threshold: float
    status: FallbackStorageTierDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackStorageTierDraftStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackStorageTierDraftStatus) -> bool:
        match self.status:
            case FallbackStorageTierDraftStatus.REQUESTED:
                return next_ == FallbackStorageTierDraftStatus.GRANTED or next_ == FallbackStorageTierDraftStatus.REVOKED
            case FallbackStorageTierDraftStatus.GRANTED:
                match next_:
                    case FallbackStorageTierDraftStatus.REVOKED | FallbackStorageTierDraftStatus.EXPIRED:
                        return True
                return False
            case FallbackStorageTierDraftStatus.REVOKED:
                match next_:
                    case FallbackStorageTierDraftStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackStorageTierDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback storage tier draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'fallback storage tier draft'} {self.code}"

    def effective_volume(self) -> float:
        return round(self.threshold + self.minimum, 2)

    def copy(self) -> FallbackStorageTierDraft:
        return FallbackStorageTierDraft(
            code=self.code,
            title=self.title,
            minimum=self.minimum,
            locale=self.locale,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_fallback_storage_tier_draft(code: str, title: str) -> FallbackStorageTierDraft:
    """Starts a fallback storage tier draft in status requested."""
    return FallbackStorageTierDraft(
        code=code,
        title=title,
        minimum=0.0,
        locale="",
        threshold=0.0,
        status=FallbackStorageTierDraftStatus.REQUESTED,
    )


class FallbackStorageTierDraftRule(Protocol):
    """A rule a fallback storage tier draft must pass. Check returns its problems, or none."""

    def check(self, item: FallbackStorageTierDraft) -> list[str]: ...


@dataclass
class FallbackStorageTierDraftCodeLengthRule:
    max_length: int

    def check(self, item: FallbackStorageTierDraft) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackStorageTierDraftRequiredTitleRule:
    message: str

    def check(self, item: FallbackStorageTierDraft) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackStorageTierDraftTitleLengthRule:
    max_length: int

    def check(self, item: FallbackStorageTierDraft) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackStorageTierDraftThresholdRangeRule:
    min: float
    max: float

    def check(self, item: FallbackStorageTierDraft) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class FallbackStorageTierDraftValidator:
    """Runs every rule of a fallback storage tier draft."""

    rules: list[FallbackStorageTierDraftRule]

    def validate(self, item: FallbackStorageTierDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackStorageTierDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackStorageTierDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_storage_tier_draft_validator() -> FallbackStorageTierDraftValidator:
    return FallbackStorageTierDraftValidator(
        rules=[FallbackStorageTierDraftCodeLengthRule(max_length=80), FallbackStorageTierDraftRequiredTitleRule(message="fallback storage tier draft needs an entry"), FallbackStorageTierDraftTitleLengthRule(max_length=86400), FallbackStorageTierDraftThresholdRangeRule(min=4.6, max=123.9)],
    )


class FallbackStorageTierDraftStore(Protocol):
    """Keeps fallback storage tier drafts by code."""

    def find(self, code: str) -> FallbackStorageTierDraft | None: ...

    def save(self, item: FallbackStorageTierDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackStorageTierDraft]: ...


@dataclass
class MemoryFallbackStorageTierDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackStorageTierDraft]
    order: list[str]

    def find(self, code: str) -> FallbackStorageTierDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackStorageTierDraft) -> None:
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

    def list(self) -> list[FallbackStorageTierDraft]:
        out: list[FallbackStorageTierDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_storage_tier_draft_store() -> FallbackStorageTierDraftStore:
    return MemoryFallbackStorageTierDraftStore(items={}, order=[])


@dataclass
class CachedFallbackStorageTierDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackStorageTierDraftStore
    entries: dict[str, FallbackStorageTierDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackStorageTierDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackStorageTierDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackStorageTierDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackStorageTierDraft]:
        return self.inner.list()


def new_cached_fallback_storage_tier_draft_store(
    inner: MemoryFallbackStorageTierDraftStore,
    ttl: int,
    clock: Clock,
) -> FallbackStorageTierDraftStore:
    return CachedFallbackStorageTierDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackStorageTierDraftQuery:
    """Selects fallback storage tier drafts. Empty fields match all."""

    locale: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackStorageTierDraft) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackStorageTierDraft]) -> list[FallbackStorageTierDraft]:
        matched: list[FallbackStorageTierDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_storage_tier_drafts(
    store: FallbackStorageTierDraftStore,
    query: FallbackStorageTierDraftQuery,
) -> list[FallbackStorageTierDraft]:
    return query.apply(store.list())


class FallbackStorageTierDraftAdjuster(Protocol):
    """One step of the fallback storage tier draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackStorageTierDraft, value: float) -> float: ...


@dataclass
class CapFallbackStorageTierDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackStorageTierDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumFallbackStorageTierDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackStorageTierDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredFallbackStorageTierDraftAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackStorageTierDraft, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FallbackStorageTierDraftEngine:
    """Runs the fallback storage tier draft steps in order and keeps a trace of each."""

    steps: list[FallbackStorageTierDraftAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: FallbackStorageTierDraft) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[FallbackStorageTierDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_fallback_storage_tier_draft_engine() -> FallbackStorageTierDraftEngine:
    return FallbackStorageTierDraftEngine(
        steps=[CapFallbackStorageTierDraftAdjuster(cap=44694.0), MinimumFallbackStorageTierDraftAdjuster(minimum=36.7), TieredFallbackStorageTierDraftAdjuster(bounds=[3405.0, 7578.0], rates=[0.88, 1.18])],
        trace=[],
        floor=1.3,
        ceiling=58801.3,
    )


@dataclass
class FallbackStorageTierDraftView:
    """How screens and exports show a fallback storage tier draft."""

    code_text: str
    title_text: str
    minimum: str
    locale_text: str
    threshold_text: str
    status_label: str


def to_fallback_storage_tier_draft_view(item: FallbackStorageTierDraft) -> FallbackStorageTierDraftView:
    return FallbackStorageTierDraftView(
        code_text=item.code,
        title_text=truncate(item.title, 64),
        minimum=format(item.minimum, ".2f"),
        locale_text=item.locale,
        threshold_text=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_storage_tier_draft_views(
    items: list[FallbackStorageTierDraft],
) -> list[FallbackStorageTierDraftView]:
    views: list[FallbackStorageTierDraftView] = []
    for item in items:
        views.append(to_fallback_storage_tier_draft_view(item))
    return views


def sum_fallback_storage_tier_draft_view(view: FallbackStorageTierDraftView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_threshold = float(view.threshold_text)
    return parsed_minimum + parsed_threshold


def fallback_storage_tier_draft_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_fallback_storage_tier_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-storage-tier-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_fallback_storage_tier_draft_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_fallback_storage_tier_draft(score: float) -> str:
    """Names the band a fallback storage tier draft score falls in."""
    if score < 30.6:
        return "critical"
    if score < 63.2:
        return "ok"
    return "watch"


def summarize_scheduled_idle_cluster_overrides_for_draft(
    items: list[ScheduledIdleClusterOverride],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_fallback_storage_tier_drafts_from_override(
    items: list[ScheduledIdleClusterOverride],
) -> list[FallbackStorageTierDraft]:
    out: list[FallbackStorageTierDraft] = []
    for item in items:
        derived = new_fallback_storage_tier_draft(item.code + "-next", item.label())
        out.append(derived)
    return out


def merge_fallback_storage_tier_draft(item: FallbackStorageTierDraft) -> str:
    return normalize_scheduled_idle_cluster_override_code(item.code)
