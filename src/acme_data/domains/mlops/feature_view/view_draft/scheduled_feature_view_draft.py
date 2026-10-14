"""Scheduled feature view drafts: the record, its validation rules, stores, calculation, views, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.feature_view.reservation.fallback_feature_view_profile import (
    fallback_feature_view_profile_bucket,
)
from acme_data.domains.mlops.feature_view.reservation.feature_view_segment import FeatureViewSegment
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ScheduledFeatureViewDraftStatus(StrEnum):
    """Where a scheduled feature view draft is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ScheduledFeatureViewDraft:
    """One scheduled feature view draft, with what the planners need to act on it."""

    code: str
    title: str
    expires_at: int
    window_days: int
    null_ratio: float
    floor_value: float
    region: str
    ceiling: float
    external_ref: str
    segment: str
    status: ScheduledFeatureViewDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledFeatureViewDraftStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ScheduledFeatureViewDraftStatus) -> bool:
        match self.status:
            case ScheduledFeatureViewDraftStatus.PROPOSED:
                return next_ == ScheduledFeatureViewDraftStatus.APPROVED or next_ == ScheduledFeatureViewDraftStatus.REJECTED
            case ScheduledFeatureViewDraftStatus.APPROVED:
                return next_ == ScheduledFeatureViewDraftStatus.REJECTED or next_ == ScheduledFeatureViewDraftStatus.WITHDRAWN
            case ScheduledFeatureViewDraftStatus.REJECTED:
                return next_ == ScheduledFeatureViewDraftStatus.WITHDRAWN
        return False

    def move_to(self, next_: ScheduledFeatureViewDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled feature view draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def weighted_load(self) -> float:
        return round(self.ceiling * float(self.window_days), 2)

    def copy(self) -> ScheduledFeatureViewDraft:
        return ScheduledFeatureViewDraft(
            code=self.code,
            title=self.title,
            expires_at=self.expires_at,
            window_days=self.window_days,
            null_ratio=self.null_ratio,
            floor_value=self.floor_value,
            region=self.region,
            ceiling=self.ceiling,
            external_ref=self.external_ref,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_scheduled_feature_view_draft(code: str, title: str) -> ScheduledFeatureViewDraft:
    """Starts a scheduled feature view draft in status proposed."""
    return ScheduledFeatureViewDraft(
        code=code,
        title=title,
        expires_at=0,
        window_days=0,
        null_ratio=0.0,
        floor_value=0.0,
        region="",
        ceiling=0.0,
        external_ref="",
        segment="",
        status=ScheduledFeatureViewDraftStatus.PROPOSED,
    )


class ScheduledFeatureViewDraftRule(Protocol):
    """A rule a scheduled feature view draft must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledFeatureViewDraft) -> list[str]: ...


@dataclass
class ScheduledFeatureViewDraftRegionLengthRule:
    max_length: int

    def check(self, item: ScheduledFeatureViewDraft) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledFeatureViewDraftWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledFeatureViewDraft) -> list[str]:
        value = item.window_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"window days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"window days {value} is above {self.max}")
        return problems


@dataclass
class ScheduledFeatureViewDraftRequiredCodeRule:
    message: str

    def check(self, item: ScheduledFeatureViewDraft) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledFeatureViewDraftValidator:
    """Runs every rule of a scheduled feature view draft."""

    rules: list[ScheduledFeatureViewDraftRule]

    def validate(self, item: ScheduledFeatureViewDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledFeatureViewDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledFeatureViewDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_feature_view_draft_validator() -> ScheduledFeatureViewDraftValidator:
    return ScheduledFeatureViewDraftValidator(
        rules=[ScheduledFeatureViewDraftRegionLengthRule(max_length=86400), ScheduledFeatureViewDraftWindowDaysRangeRule(min=32, max=3600), ScheduledFeatureViewDraftRequiredCodeRule(message="scheduled feature view draft needs an entry")],
    )


class ScheduledFeatureViewDraftStore(Protocol):
    """Keeps scheduled feature view drafts by code."""

    def find(self, code: str) -> ScheduledFeatureViewDraft | None: ...

    def save(self, item: ScheduledFeatureViewDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledFeatureViewDraft]: ...


@dataclass
class MemoryScheduledFeatureViewDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledFeatureViewDraft]
    order: list[str]

    def find(self, code: str) -> ScheduledFeatureViewDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledFeatureViewDraft) -> None:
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

    def list(self) -> list[ScheduledFeatureViewDraft]:
        out: list[ScheduledFeatureViewDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_feature_view_draft_store() -> ScheduledFeatureViewDraftStore:
    return MemoryScheduledFeatureViewDraftStore(items={}, order=[])


@dataclass
class CachedScheduledFeatureViewDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledFeatureViewDraftStore
    entries: dict[str, ScheduledFeatureViewDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledFeatureViewDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledFeatureViewDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledFeatureViewDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledFeatureViewDraft]:
        return self.inner.list()


def new_cached_scheduled_feature_view_draft_store(
    inner: MemoryScheduledFeatureViewDraftStore,
    ttl: int,
    clock: Clock,
) -> ScheduledFeatureViewDraftStore:
    return CachedScheduledFeatureViewDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledFeatureViewDraftQuery:
    """Selects scheduled feature view drafts. Empty fields match all."""

    region: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledFeatureViewDraft) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledFeatureViewDraft]) -> list[ScheduledFeatureViewDraft]:
        matched: list[ScheduledFeatureViewDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_feature_view_drafts(
    store: ScheduledFeatureViewDraftStore,
    query: ScheduledFeatureViewDraftQuery,
) -> list[ScheduledFeatureViewDraft]:
    return query.apply(store.list())


class ScheduledFeatureViewDraftAdjuster(Protocol):
    """One step of the scheduled feature view draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledFeatureViewDraft, value: float) -> float: ...


@dataclass
class RoundingScheduledFeatureViewDraftAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledFeatureViewDraft, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumScheduledFeatureViewDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledFeatureViewDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedScheduledFeatureViewDraftAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledFeatureViewDraft, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapScheduledFeatureViewDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledFeatureViewDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentScheduledFeatureViewDraftAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledFeatureViewDraft, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledFeatureViewDraftWindowDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus window days times {self.weight}"

    def adjust(self, item: ScheduledFeatureViewDraft, value: float) -> float:
        return value + float(item.window_days) * self.weight


@dataclass
class ScheduledFeatureViewDraftEngine:
    """Runs the scheduled feature view draft steps in order and keeps a trace of each."""

    steps: list[ScheduledFeatureViewDraftAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ScheduledFeatureViewDraft) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledFeatureViewDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_scheduled_feature_view_draft_engine(flags: Registry) -> ScheduledFeatureViewDraftEngine:
    return ScheduledFeatureViewDraftEngine(
        steps=[RoundingScheduledFeatureViewDraftAdjuster(step=0.5), MinimumScheduledFeatureViewDraftAdjuster(minimum=28.3), FlaggedScheduledFeatureViewDraftAdjuster(flags=flags, flag="scheduled-feature-view-draft-global", percent=-6.4), CapScheduledFeatureViewDraftAdjuster(cap=32585.0), PercentScheduledFeatureViewDraftAdjuster(percent=0.6), ScheduledFeatureViewDraftWindowDaysOffsetAdjuster(weight=0.73)],
        trace=[],
        floor=0.1,
        ceiling=51195.8,
    )


@dataclass
class ScheduledFeatureViewDraftView:
    """How screens and exports show a scheduled feature view draft."""

    code_text: str
    title: str
    expires_at_text: str
    window_days_text: str
    null_ratio: str
    floor_value: str
    region: str
    ceiling: str
    external_ref: str
    segment_text: str
    status_label: str


def to_scheduled_feature_view_draft_view(item: ScheduledFeatureViewDraft) -> ScheduledFeatureViewDraftView:
    return ScheduledFeatureViewDraftView(
        code_text=item.code,
        title=item.title,
        expires_at_text=str(item.expires_at),
        window_days_text=str(item.window_days),
        null_ratio=format(item.null_ratio, ".2f"),
        floor_value=format(item.floor_value, ".2f"),
        region=item.region,
        ceiling=format(item.ceiling, ".2f"),
        external_ref=item.external_ref,
        segment_text=item.segment,
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_feature_view_draft_views(
    items: list[ScheduledFeatureViewDraft],
) -> list[ScheduledFeatureViewDraftView]:
    views: list[ScheduledFeatureViewDraftView] = []
    for item in items:
        views.append(to_scheduled_feature_view_draft_view(item))
    return views


def sum_scheduled_feature_view_draft_view(view: ScheduledFeatureViewDraftView) -> float:
    parsed_expires_at = int(view.expires_at_text)
    parsed_window_days = int(view.window_days_text)
    parsed_null_ratio = float(view.null_ratio)
    return float(parsed_expires_at) + float(parsed_window_days) + parsed_null_ratio


def scheduled_feature_view_draft_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 94778.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 94778.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_scheduled_feature_view_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-feature-view-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_scheduled_feature_view_draft_code(code: str) -> str:
    """Puts a scheduled feature view draft code in its canonical SFVD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SFVD-"):
        return clean
    return f"SFVD-{clean.replace(' ', '-')}"


def summarize_feature_view_segments_for_draft(items: list[FeatureViewSegment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_scheduled_feature_view_drafts_from_segment(
    items: list[FeatureViewSegment],
) -> list[ScheduledFeatureViewDraft]:
    out: list[ScheduledFeatureViewDraft] = []
    for item in items:
        derived = new_scheduled_feature_view_draft(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def normalize_scheduled_feature_view_draft(item: ScheduledFeatureViewDraft) -> str:
    return fallback_feature_view_profile_bucket(item.weighted_load())
