"""Scheduled exposure rollups: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.analysis.adaptive_analysis_entry.analysis_ledger import AnalysisLedger
from acme_data.domains.experimentation.analysis.adaptive_analysis_entry.batched_analysis_tier import (
    batched_analysis_tier_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ScheduledExposureRollupStatus(StrEnum):
    """Where a scheduled exposure rollup is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ScheduledExposureRollup:
    """A scheduled exposure rollup as the exposure team keeps it."""

    code: str
    label: str
    description: str
    updated_at: int
    window_days: int
    phone: str
    archived: bool
    tags: list[str]
    status: ScheduledExposureRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledExposureRollupStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ScheduledExposureRollupStatus) -> bool:
        match self.status:
            case ScheduledExposureRollupStatus.OPEN:
                match next_:
                    case ScheduledExposureRollupStatus.RESOLVED | ScheduledExposureRollupStatus.ARCHIVED:
                        return True
                return False
            case ScheduledExposureRollupStatus.IN_REVIEW:
                return next_ == ScheduledExposureRollupStatus.REOPENED or next_ == ScheduledExposureRollupStatus.ARCHIVED
            case ScheduledExposureRollupStatus.RESOLVED:
                match next_:
                    case ScheduledExposureRollupStatus.REOPENED:
                        return True
                return False
            case ScheduledExposureRollupStatus.REOPENED:
                return next_ == ScheduledExposureRollupStatus.ARCHIVED
        return False

    def move_to(self, next_: ScheduledExposureRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled exposure rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_value(self) -> float:
        return round(float(self.window_days) - float(self.updated_at), 2)

    def copy(self) -> ScheduledExposureRollup:
        return ScheduledExposureRollup(
            code=self.code,
            label=self.label,
            description=self.description,
            updated_at=self.updated_at,
            window_days=self.window_days,
            phone=self.phone,
            archived=self.archived,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_scheduled_exposure_rollup(code: str, label: str) -> ScheduledExposureRollup:
    """Starts a scheduled exposure rollup in status open."""
    return ScheduledExposureRollup(
        code=code,
        label=label,
        description="",
        updated_at=0,
        window_days=0,
        phone="",
        archived=False,
        tags=[],
        status=ScheduledExposureRollupStatus.OPEN,
    )


class ScheduledExposureRollupRule(Protocol):
    """A rule a scheduled exposure rollup must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledExposureRollup) -> list[str]: ...


@dataclass
class ScheduledExposureRollupArchivedGuardRule:
    limit: int

    def check(self, item: ScheduledExposureRollup) -> list[str]:
        if item.archived and item.updated_at > self.limit:
            return [f"updated at {item.updated_at} exceeds {self.limit} while archived"]
        return []


@dataclass
class ScheduledExposureRollupAllowedDescriptionRule:
    allowed: list[str]

    def check(self, item: ScheduledExposureRollup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.description) in self.allowed:
            return [f"description {item.description} is not allowed"]
        return []


@dataclass
class ScheduledExposureRollupTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: ScheduledExposureRollup) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class ScheduledExposureRollupLabelLengthRule:
    max_length: int

    def check(self, item: ScheduledExposureRollup) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledExposureRollupCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledExposureRollup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledExposureRollupRequiredLabelRule:
    message: str

    def check(self, item: ScheduledExposureRollup) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledExposureRollupValidator:
    """Runs every rule of a scheduled exposure rollup."""

    rules: list[ScheduledExposureRollupRule]

    def validate(self, item: ScheduledExposureRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledExposureRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledExposureRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_exposure_rollup_validator() -> ScheduledExposureRollupValidator:
    return ScheduledExposureRollupValidator(
        rules=[ScheduledExposureRollupArchivedGuardRule(limit=32), ScheduledExposureRollupAllowedDescriptionRule(allowed=["strict"]), ScheduledExposureRollupTagsLimitRule(max_count=80, banned=["lenient", "scheduled"]), ScheduledExposureRollupLabelLengthRule(max_length=3600), ScheduledExposureRollupCodePrefixRule(prefix="ACM"), ScheduledExposureRollupRequiredLabelRule(message="scheduled exposure rollup needs an entry")],
    )


class ScheduledExposureRollupStore(Protocol):
    """Keeps scheduled exposure rollups by code."""

    def find(self, code: str) -> ScheduledExposureRollup | None: ...

    def save(self, item: ScheduledExposureRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledExposureRollup]: ...


@dataclass
class MemoryScheduledExposureRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledExposureRollup]
    order: list[str]

    def find(self, code: str) -> ScheduledExposureRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledExposureRollup) -> None:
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

    def list(self) -> list[ScheduledExposureRollup]:
        out: list[ScheduledExposureRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_exposure_rollup_store() -> ScheduledExposureRollupStore:
    return MemoryScheduledExposureRollupStore(items={}, order=[])


@dataclass
class CachedScheduledExposureRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledExposureRollupStore
    entries: dict[str, ScheduledExposureRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledExposureRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledExposureRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledExposureRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledExposureRollup]:
        return self.inner.list()


def new_cached_scheduled_exposure_rollup_store(
    inner: MemoryScheduledExposureRollupStore,
    ttl: int,
    clock: Clock,
) -> ScheduledExposureRollupStore:
    return CachedScheduledExposureRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledExposureRollupQuery:
    """Selects scheduled exposure rollups. Empty fields match all."""

    label: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledExposureRollup) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledExposureRollup]) -> list[ScheduledExposureRollup]:
        matched: list[ScheduledExposureRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_exposure_rollups(
    store: ScheduledExposureRollupStore,
    query: ScheduledExposureRollupQuery,
) -> list[ScheduledExposureRollup]:
    return query.apply(store.list())


class ScheduledExposureRollupFactor(Protocol):
    """One step of the scheduled exposure rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledExposureRollup, value: float) -> float: ...


@dataclass
class TieredScheduledExposureRollupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledExposureRollup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapScheduledExposureRollupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledExposureRollup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumScheduledExposureRollupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledExposureRollup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LabelScheduledExposureRollupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ScheduledExposureRollup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingScheduledExposureRollupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledExposureRollup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ScheduledExposureRollupEngine:
    """Runs the scheduled exposure rollup steps in order and keeps a trace of each."""

    steps: list[ScheduledExposureRollupFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ScheduledExposureRollup) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledExposureRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_scheduled_exposure_rollup_engine() -> ScheduledExposureRollupEngine:
    return ScheduledExposureRollupEngine(
        steps=[TieredScheduledExposureRollupAdjuster(bounds=[869.0, 3112.0], rates=[1.02, 0.84]), CapScheduledExposureRollupAdjuster(cap=1187.0), MinimumScheduledExposureRollupAdjuster(minimum=20.9), LabelScheduledExposureRollupAdjuster(factors={"retail": 0.91}), RoundingScheduledExposureRollupAdjuster(step=5.0)],
        trace=[],
        floor=0.9,
        ceiling=29546.3,
    )


@dataclass
class ScheduledExposureRollupView:
    """How screens and exports show a scheduled exposure rollup."""

    code: str
    label_text: str
    description: str
    updated_at: str
    window_days: str
    phone: str
    archived: str
    status_label: str


def to_scheduled_exposure_rollup_view(item: ScheduledExposureRollup) -> ScheduledExposureRollupView:
    return ScheduledExposureRollupView(
        code=item.code,
        label_text=item.label,
        description=item.description,
        updated_at=str(item.updated_at),
        window_days=str(item.window_days),
        phone=item.phone,
        archived=f"{item.archived}",
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_exposure_rollup_views(items: list[ScheduledExposureRollup]) -> list[ScheduledExposureRollupView]:
    views: list[ScheduledExposureRollupView] = []
    for item in items:
        views.append(to_scheduled_exposure_rollup_view(item))
    return views


def sum_scheduled_exposure_rollup_view(view: ScheduledExposureRollupView) -> float:
    parsed_updated_at = int(view.updated_at)
    parsed_window_days = int(view.window_days)
    return float(parsed_updated_at) + float(parsed_window_days)


@dataclass
class ScheduledExposureRollupWorkflow:
    """Moves scheduled exposure rollups through their life cycle and keeps a journal of what it did."""

    store: ScheduledExposureRollupStore
    validator: ScheduledExposureRollupValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledExposureRollupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled exposure rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledExposureRollupStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled exposure rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledExposureRollupStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled exposure rollup {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_scheduled_exposure_rollup_workflow(
    store: ScheduledExposureRollupStore,
    clock: Clock,
) -> ScheduledExposureRollupWorkflow:
    return ScheduledExposureRollupWorkflow(
        store=store,
        validator=default_scheduled_exposure_rollup_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_exposure_rollup_engine(),
    )


def merge_scheduled_exposure_rollup_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_scheduled_exposure_rollup(score: float) -> str:
    """Names the band a scheduled exposure rollup score falls in."""
    if score < 9.0:
        return "elevated"
    if score < 87.6:
        return "minimal"
    return "ok"


def probe_scheduled_exposure_rollup() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-exposure-rollup")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def scheduled_exposure_rollup_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_analysis_ledgers_for_rollup(items: list[AnalysisLedger]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_scheduled_exposure_rollups_from_ledger(items: list[AnalysisLedger]) -> list[ScheduledExposureRollup]:
    out: list[ScheduledExposureRollup] = []
    for item in items:
        derived = new_scheduled_exposure_rollup(item.code + "-plan", item.label())
        out.append(derived)
    return out


def assign_scheduled_exposure_rollup(item: ScheduledExposureRollup) -> str:
    return batched_analysis_tier_bucket(item.adjusted_value())
