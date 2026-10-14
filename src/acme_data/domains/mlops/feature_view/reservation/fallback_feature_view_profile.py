"""Fallback feature view profiles: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.rollback.audit.manual_rollback_schedule import (
    ManualRollbackSchedule,
    manual_rollback_schedule_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class FallbackFeatureViewProfileStatus(StrEnum):
    """Where a fallback feature view profile is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class FallbackFeatureViewProfile:
    """A fallback feature view profile as the feature view team keeps it."""

    code: str
    label: str
    maximum: float
    created_at: int
    active: bool
    status: FallbackFeatureViewProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackFeatureViewProfileStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackFeatureViewProfileStatus) -> bool:
        match self.status:
            case FallbackFeatureViewProfileStatus.REQUESTED:
                return next_ == FallbackFeatureViewProfileStatus.EXPIRED
            case FallbackFeatureViewProfileStatus.GRANTED:
                return next_ == FallbackFeatureViewProfileStatus.REVOKED or next_ == FallbackFeatureViewProfileStatus.EXPIRED
            case FallbackFeatureViewProfileStatus.REVOKED:
                return next_ == FallbackFeatureViewProfileStatus.EXPIRED
        return False

    def move_to(self, next_: FallbackFeatureViewProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback feature view profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_load(self) -> float:
        return round(float(self.created_at) * self.maximum, 2)

    def copy(self) -> FallbackFeatureViewProfile:
        return FallbackFeatureViewProfile(
            code=self.code,
            label=self.label,
            maximum=self.maximum,
            created_at=self.created_at,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_fallback_feature_view_profile(code: str, label: str) -> FallbackFeatureViewProfile:
    """Starts a fallback feature view profile in status requested."""
    return FallbackFeatureViewProfile(
        code=code,
        label=label,
        maximum=0.0,
        created_at=0,
        active=False,
        status=FallbackFeatureViewProfileStatus.REQUESTED,
    )


class FallbackFeatureViewProfileRule(Protocol):
    """A rule a fallback feature view profile must pass. Check returns its problems, or none."""

    def check(self, item: FallbackFeatureViewProfile) -> list[str]: ...


@dataclass
class FallbackFeatureViewProfileCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: FallbackFeatureViewProfile) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class FallbackFeatureViewProfileCodePrefixRule:
    prefix: str

    def check(self, item: FallbackFeatureViewProfile) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackFeatureViewProfileActiveGuardRule:
    limit: float

    def check(self, item: FallbackFeatureViewProfile) -> list[str]:
        if item.active and item.maximum > self.limit:
            return [f"maximum {item.maximum} exceeds {self.limit} while active"]
        return []


@dataclass
class FallbackFeatureViewProfileRequiredLabelRule:
    message: str

    def check(self, item: FallbackFeatureViewProfile) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackFeatureViewProfileAllowedLabelRule:
    allowed: list[str]

    def check(self, item: FallbackFeatureViewProfile) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is below minimum"]
        return []


@dataclass
class FallbackFeatureViewProfileMaximumRangeRule:
    min: float
    max: float

    def check(self, item: FallbackFeatureViewProfile) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackFeatureViewProfileValidator:
    """Runs every rule of a fallback feature view profile."""

    rules: list[FallbackFeatureViewProfileRule]

    def validate(self, item: FallbackFeatureViewProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackFeatureViewProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackFeatureViewProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_feature_view_profile_validator() -> FallbackFeatureViewProfileValidator:
    return FallbackFeatureViewProfileValidator(
        rules=[FallbackFeatureViewProfileCreatedAtRangeRule(min=64, max=64), FallbackFeatureViewProfileCodePrefixRule(prefix="Q"), FallbackFeatureViewProfileActiveGuardRule(limit=9.7), FallbackFeatureViewProfileRequiredLabelRule(message="fallback feature view profile needs an entry"), FallbackFeatureViewProfileAllowedLabelRule(allowed=["strict", "global", "strict"]), FallbackFeatureViewProfileMaximumRangeRule(min=8.0, max=282.1)],
    )


class FallbackFeatureViewProfileStore(Protocol):
    """Keeps fallback feature view profiles by code."""

    def find(self, code: str) -> FallbackFeatureViewProfile | None: ...

    def save(self, item: FallbackFeatureViewProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackFeatureViewProfile]: ...


@dataclass
class MemoryFallbackFeatureViewProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackFeatureViewProfile]
    order: list[str]

    def find(self, code: str) -> FallbackFeatureViewProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackFeatureViewProfile) -> None:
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

    def list(self) -> list[FallbackFeatureViewProfile]:
        out: list[FallbackFeatureViewProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_feature_view_profile_store() -> FallbackFeatureViewProfileStore:
    return MemoryFallbackFeatureViewProfileStore(items={}, order=[])


@dataclass
class CachedFallbackFeatureViewProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackFeatureViewProfileStore
    entries: dict[str, FallbackFeatureViewProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackFeatureViewProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackFeatureViewProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackFeatureViewProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackFeatureViewProfile]:
        return self.inner.list()


def new_cached_fallback_feature_view_profile_store(
    inner: MemoryFallbackFeatureViewProfileStore,
    ttl: int,
    clock: Clock,
) -> FallbackFeatureViewProfileStore:
    return CachedFallbackFeatureViewProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackFeatureViewProfileQuery:
    """Selects fallback feature view profiles. Empty fields match all."""

    label: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackFeatureViewProfile) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackFeatureViewProfile]) -> list[FallbackFeatureViewProfile]:
        matched: list[FallbackFeatureViewProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_feature_view_profiles(
    store: FallbackFeatureViewProfileStore,
    query: FallbackFeatureViewProfileQuery,
) -> list[FallbackFeatureViewProfile]:
    return query.apply(store.list())


class FallbackFeatureViewProfileFactor(Protocol):
    """One step of the fallback feature view profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackFeatureViewProfile, value: float) -> float: ...


@dataclass
class LabelFallbackFeatureViewProfileAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: FallbackFeatureViewProfile, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredFallbackFeatureViewProfileAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackFeatureViewProfile, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapFallbackFeatureViewProfileAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackFeatureViewProfile, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumFallbackFeatureViewProfileAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackFeatureViewProfile, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentFallbackFeatureViewProfileAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackFeatureViewProfile, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingFallbackFeatureViewProfileAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackFeatureViewProfile, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FallbackFeatureViewProfileEngine:
    """Runs the fallback feature view profile steps in order and keeps a trace of each."""

    steps: list[FallbackFeatureViewProfileFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: FallbackFeatureViewProfile) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackFeatureViewProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_fallback_feature_view_profile_engine() -> FallbackFeatureViewProfileEngine:
    return FallbackFeatureViewProfileEngine(
        steps=[LabelFallbackFeatureViewProfileAdjuster(factors={"east": 0.9}), TieredFallbackFeatureViewProfileAdjuster(bounds=[3065.0, 6028.0], rates=[0.82, 1.16]), CapFallbackFeatureViewProfileAdjuster(cap=929.0), MinimumFallbackFeatureViewProfileAdjuster(minimum=0.4), PercentFallbackFeatureViewProfileAdjuster(percent=-5.3), RoundingFallbackFeatureViewProfileAdjuster(step=5.0)],
        trace=[],
        floor=4.5,
        ceiling=96934.5,
    )


@dataclass
class FallbackFeatureViewProfileView:
    """How screens and exports show a fallback feature view profile."""

    code: str
    label: str
    maximum: str
    created_at: str
    active_text: str
    status_label: str


def to_fallback_feature_view_profile_view(item: FallbackFeatureViewProfile) -> FallbackFeatureViewProfileView:
    return FallbackFeatureViewProfileView(
        code=truncate(item.code, 80),
        label=item.label,
        maximum=format(item.maximum, ".2f"),
        created_at=str(item.created_at),
        active_text=f"{item.active}",
        status_label=f"{item.status}".upper(),
    )


def to_fallback_feature_view_profile_views(
    items: list[FallbackFeatureViewProfile],
) -> list[FallbackFeatureViewProfileView]:
    views: list[FallbackFeatureViewProfileView] = []
    for item in items:
        views.append(to_fallback_feature_view_profile_view(item))
    return views


def sum_fallback_feature_view_profile_view(view: FallbackFeatureViewProfileView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_created_at = int(view.created_at)
    return parsed_maximum + float(parsed_created_at)


@dataclass
class FallbackFeatureViewProfileReport:
    """Totals of fallback feature view profiles by label."""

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


def build_fallback_feature_view_profile_report(
    title: str,
    items: list[FallbackFeatureViewProfile],
    clock: Clock,
) -> FallbackFeatureViewProfileReport:
    groups: dict[str, list[FallbackFeatureViewProfile]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FallbackFeatureViewProfile] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return FallbackFeatureViewProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackFeatureViewProfileWorkflow:
    """Moves fallback feature view profiles through their life cycle and keeps a journal of what it did."""

    store: FallbackFeatureViewProfileStore
    validator: FallbackFeatureViewProfileValidator
    clock: Clock
    journal: list[str]
    engine: FallbackFeatureViewProfileEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback feature view profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackFeatureViewProfileStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback feature view profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackFeatureViewProfileStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback feature view profile {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_fallback_feature_view_profile_workflow(
    store: FallbackFeatureViewProfileStore,
    clock: Clock,
) -> FallbackFeatureViewProfileWorkflow:
    return FallbackFeatureViewProfileWorkflow(
        store=store,
        validator=default_fallback_feature_view_profile_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_feature_view_profile_engine(),
    )


def probe_fallback_feature_view_profile() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-feature-view-profile")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def fallback_feature_view_profile_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def fallback_feature_view_profile_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def summarize_manual_rollback_schedules_for_profile(items: list[ManualRollbackSchedule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_fallback_feature_view_profiles_from_schedule(
    items: list[ManualRollbackSchedule],
) -> list[FallbackFeatureViewProfile]:
    out: list[FallbackFeatureViewProfile] = []
    for item in items:
        derived = new_fallback_feature_view_profile(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def split_fallback_feature_view_profile(item: FallbackFeatureViewProfile) -> float:
    return manual_rollback_schedule_weight(2, True)
