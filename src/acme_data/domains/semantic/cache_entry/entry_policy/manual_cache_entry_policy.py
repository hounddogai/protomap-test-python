"""Manual cache entry policies: the record, its validation rules, stores, calculation, views, reports, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.join_path.threshold.adaptive_join_path_window import AdaptiveJoinPathWindow
from acme_data.domains.semantic.join_path.threshold.scheduled_join_path_threshold import (
    scheduled_join_path_threshold_weight,
)
from acme_data.domains.semantic.measure.segment.tiered_measure_slot import (
    TieredMeasureSlot,
    classify_tiered_measure_slot,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualCacheEntryPolicyStatus(StrEnum):
    """Where a manual cache entry policy is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ManualCacheEntryPolicy:
    """A manual cache entry policy as the cache entry team keeps it."""

    code: str
    name: str
    ends_at: int
    segment: str
    score: float
    phone: str
    weight: float
    timezone: str
    sample_rate: float
    status: ManualCacheEntryPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualCacheEntryPolicyStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ManualCacheEntryPolicyStatus) -> bool:
        match self.status:
            case ManualCacheEntryPolicyStatus.DRAFT:
                return next_ == ManualCacheEntryPolicyStatus.PENDING or next_ == ManualCacheEntryPolicyStatus.SUSPENDED
            case ManualCacheEntryPolicyStatus.PENDING:
                match next_:
                    case ManualCacheEntryPolicyStatus.ACTIVE | ManualCacheEntryPolicyStatus.CLOSED:
                        return True
                return False
            case ManualCacheEntryPolicyStatus.ACTIVE:
                match next_:
                    case ManualCacheEntryPolicyStatus.SUSPENDED | ManualCacheEntryPolicyStatus.CLOSED:
                        return True
                return False
            case ManualCacheEntryPolicyStatus.SUSPENDED:
                return next_ == ManualCacheEntryPolicyStatus.CLOSED
        return False

    def move_to(self, next_: ManualCacheEntryPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual cache entry policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def effective_total(self) -> float:
        return round(self.score * float(self.ends_at), 2)

    def copy(self) -> ManualCacheEntryPolicy:
        return ManualCacheEntryPolicy(
            code=self.code,
            name=self.name,
            ends_at=self.ends_at,
            segment=self.segment,
            score=self.score,
            phone=self.phone,
            weight=self.weight,
            timezone=self.timezone,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_manual_cache_entry_policy(code: str, name: str) -> ManualCacheEntryPolicy:
    """Starts a manual cache entry policy in status draft."""
    return ManualCacheEntryPolicy(
        code=code,
        name=name,
        ends_at=0,
        segment="",
        score=0.0,
        phone="",
        weight=0.0,
        timezone="",
        sample_rate=0.0,
        status=ManualCacheEntryPolicyStatus.DRAFT,
    )


class ManualCacheEntryPolicyRule(Protocol):
    """A rule a manual cache entry policy must pass. Check returns its problems, or none."""

    def check(self, item: ManualCacheEntryPolicy) -> list[str]: ...


@dataclass
class ManualCacheEntryPolicyRequiredCodeRule:
    message: str

    def check(self, item: ManualCacheEntryPolicy) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualCacheEntryPolicyPhoneLengthRule:
    max_length: int

    def check(self, item: ManualCacheEntryPolicy) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualCacheEntryPolicyCodePrefixRule:
    prefix: str

    def check(self, item: ManualCacheEntryPolicy) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualCacheEntryPolicyValidator:
    """Runs every rule of a manual cache entry policy."""

    rules: list[ManualCacheEntryPolicyRule]

    def validate(self, item: ManualCacheEntryPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualCacheEntryPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualCacheEntryPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_cache_entry_policy_validator() -> ManualCacheEntryPolicyValidator:
    return ManualCacheEntryPolicyValidator(
        rules=[ManualCacheEntryPolicyRequiredCodeRule(message="manual cache entry policy needs this field"), ManualCacheEntryPolicyPhoneLengthRule(max_length=64), ManualCacheEntryPolicyCodePrefixRule(prefix="OPS")],
    )


class ManualCacheEntryPolicyStore(Protocol):
    """Keeps manual cache entry policies by code."""

    def find(self, code: str) -> ManualCacheEntryPolicy | None: ...

    def save(self, item: ManualCacheEntryPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualCacheEntryPolicy]: ...


@dataclass
class MemoryManualCacheEntryPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualCacheEntryPolicy]
    order: list[str]

    def find(self, code: str) -> ManualCacheEntryPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualCacheEntryPolicy) -> None:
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

    def list(self) -> list[ManualCacheEntryPolicy]:
        out: list[ManualCacheEntryPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_cache_entry_policy_store() -> ManualCacheEntryPolicyStore:
    return MemoryManualCacheEntryPolicyStore(items={}, order=[])


@dataclass
class CachedManualCacheEntryPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualCacheEntryPolicyStore
    entries: dict[str, ManualCacheEntryPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualCacheEntryPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualCacheEntryPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualCacheEntryPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualCacheEntryPolicy]:
        return self.inner.list()


def new_cached_manual_cache_entry_policy_store(
    inner: MemoryManualCacheEntryPolicyStore,
    ttl: int,
    clock: Clock,
) -> ManualCacheEntryPolicyStore:
    return CachedManualCacheEntryPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualCacheEntryPolicyQuery:
    """Selects manual cache entry policies. Empty fields match all."""

    segment: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualCacheEntryPolicy) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualCacheEntryPolicy]) -> list[ManualCacheEntryPolicy]:
        matched: list[ManualCacheEntryPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_cache_entry_policies(
    store: ManualCacheEntryPolicyStore,
    query: ManualCacheEntryPolicyQuery,
) -> list[ManualCacheEntryPolicy]:
    return query.apply(store.list())


class ManualCacheEntryPolicyStep(Protocol):
    """One step of the manual cache entry policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualCacheEntryPolicy, value: float) -> float: ...


@dataclass
class PercentManualCacheEntryPolicyAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualCacheEntryPolicy, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingManualCacheEntryPolicyAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualCacheEntryPolicy, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapManualCacheEntryPolicyAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualCacheEntryPolicy, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedManualCacheEntryPolicyAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualCacheEntryPolicy, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualCacheEntryPolicyEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: ManualCacheEntryPolicy, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class MinimumManualCacheEntryPolicyAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualCacheEntryPolicy, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ManualCacheEntryPolicyEngine:
    """Runs the manual cache entry policy steps in order and keeps a trace of each."""

    steps: list[ManualCacheEntryPolicyStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ManualCacheEntryPolicy) -> float:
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

    def evaluate_all(self, items: list[ManualCacheEntryPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_manual_cache_entry_policy_engine(flags: Registry) -> ManualCacheEntryPolicyEngine:
    return ManualCacheEntryPolicyEngine(
        steps=[PercentManualCacheEntryPolicyAdjuster(percent=10.5), RoundingManualCacheEntryPolicyAdjuster(step=1.0), CapManualCacheEntryPolicyAdjuster(cap=26905.0), FlaggedManualCacheEntryPolicyAdjuster(flags=flags, flag="manual-cache-entry-policy-rolling", percent=-7.8), ManualCacheEntryPolicyEndsAtOffsetAdjuster(weight=1.78), MinimumManualCacheEntryPolicyAdjuster(minimum=2.4)],
        trace=[],
        floor=0.5,
        ceiling=1559.1,
    )


@dataclass
class ManualCacheEntryPolicyView:
    """How screens and exports show a manual cache entry policy."""

    code: str
    name: str
    ends_at: str
    segment: str
    score: str
    phone: str
    weight: str
    timezone: str
    sample_rate_text: str
    status_label: str


def to_manual_cache_entry_policy_view(item: ManualCacheEntryPolicy) -> ManualCacheEntryPolicyView:
    return ManualCacheEntryPolicyView(
        code=truncate(item.code, 80),
        name=item.name,
        ends_at=str(item.ends_at),
        segment=item.segment,
        score=format(item.score, ".2f"),
        phone=item.phone,
        weight=format(item.weight, ".2f"),
        timezone=item.timezone,
        sample_rate_text=format(item.sample_rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_manual_cache_entry_policy_views(items: list[ManualCacheEntryPolicy]) -> list[ManualCacheEntryPolicyView]:
    views: list[ManualCacheEntryPolicyView] = []
    for item in items:
        views.append(to_manual_cache_entry_policy_view(item))
    return views


def sum_manual_cache_entry_policy_view(view: ManualCacheEntryPolicyView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_score = float(view.score)
    parsed_weight = float(view.weight)
    return float(parsed_ends_at) + parsed_score + parsed_weight


@dataclass
class ManualCacheEntryPolicyReport:
    """Totals of manual cache entry policies by segment."""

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


def build_manual_cache_entry_policy_report(
    title: str,
    items: list[ManualCacheEntryPolicy],
    clock: Clock,
) -> ManualCacheEntryPolicyReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return ManualCacheEntryPolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_manual_cache_entry_policy(score: float) -> str:
    """Names the band a manual cache entry policy score falls in."""
    if score < 5.1:
        return "critical"
    if score < 5.8:
        return "watch"
    if score < 42.3:
        return "low"
    if score < 71.8:
        return "high"
    return "elevated"


def merge_manual_cache_entry_policy_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_tiered_measure_slots_for_policy(items: list[TieredMeasureSlot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_manual_cache_entry_policies_from_slot(items: list[TieredMeasureSlot]) -> list[ManualCacheEntryPolicy]:
    out: list[ManualCacheEntryPolicy] = []
    for item in items:
        derived = new_manual_cache_entry_policy(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def allocate_manual_cache_entry_policy(item: ManualCacheEntryPolicy) -> str:
    return classify_tiered_measure_slot(item.effective_total())


def summarize_adaptive_join_path_windows_for_policy(items: list[AdaptiveJoinPathWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_manual_cache_entry_policies_from_window(
    items: list[AdaptiveJoinPathWindow],
) -> list[ManualCacheEntryPolicy]:
    out: list[ManualCacheEntryPolicy] = []
    for item in items:
        derived = new_manual_cache_entry_policy(item.code + "-draft", item.label())
        out.append(derived)
    return out


def settle_manual_cache_entry_policy(item: ManualCacheEntryPolicy) -> float:
    return scheduled_join_path_threshold_weight(9, True)
