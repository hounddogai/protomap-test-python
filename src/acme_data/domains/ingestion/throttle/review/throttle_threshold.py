"""Throttle thresholds: the record, its validation rules, stores, calculation, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.sync_run.milestone.sync_run_draft import (
    SyncRunDraft,
    normalize_sync_run_draft_code,
)
from acme_data.domains.ingestion.throttle.quota.throttle_allocation import throttle_allocation_bucket
from acme_data.domains.ingestion.throttle.quota.throttle_budget import ThrottleBudget
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ThrottleThresholdStatus(StrEnum):
    """Where a throttle threshold is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ThrottleThreshold:
    """One throttle threshold, with what the planners need to act on it."""

    code: str
    name: str
    reviewer: str
    sample_rate: float
    retries: int
    ratio: float
    contact_email: str
    summary: str
    title: str
    segment: str
    status: ThrottleThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ThrottleThresholdStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ThrottleThresholdStatus) -> bool:
        match self.status:
            case ThrottleThresholdStatus.IDLE:
                match next_:
                    case ThrottleThresholdStatus.WARMING:
                        return True
                return False
            case ThrottleThresholdStatus.WARMING:
                match next_:
                    case ThrottleThresholdStatus.STOPPED:
                        return True
                return False
            case ThrottleThresholdStatus.READY:
                return next_ == ThrottleThresholdStatus.DRAINING
            case ThrottleThresholdStatus.DRAINING:
                return next_ == ThrottleThresholdStatus.STOPPED
        return False

    def move_to(self, next_: ThrottleThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"throttle threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'throttle threshold'} {self.code}"

    def effective_volume(self) -> float:
        return round(self.ratio - float(self.retries), 2)

    def copy(self) -> ThrottleThreshold:
        return ThrottleThreshold(
            code=self.code,
            name=self.name,
            reviewer=self.reviewer,
            sample_rate=self.sample_rate,
            retries=self.retries,
            ratio=self.ratio,
            contact_email=self.contact_email,
            summary=self.summary,
            title=self.title,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_throttle_threshold(code: str, name: str) -> ThrottleThreshold:
    """Starts a throttle threshold in status idle."""
    return ThrottleThreshold(
        code=code,
        name=name,
        reviewer="",
        sample_rate=0.0,
        retries=0,
        ratio=0.0,
        contact_email="",
        summary="",
        title="",
        segment="",
        status=ThrottleThresholdStatus.IDLE,
    )


class ThrottleThresholdRule(Protocol):
    """A rule a throttle threshold must pass. Check returns its problems, or none."""

    def check(self, item: ThrottleThreshold) -> list[str]: ...


@dataclass
class ThrottleThresholdRatioRangeRule:
    min: float
    max: float

    def check(self, item: ThrottleThreshold) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class ThrottleThresholdAllowedSummaryRule:
    allowed: list[str]

    def check(self, item: ThrottleThreshold) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.summary) in self.allowed:
            return [f"summary {item.summary} is not allowed"]
        return []


@dataclass
class ThrottleThresholdNameLengthRule:
    max_length: int

    def check(self, item: ThrottleThreshold) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ThrottleThresholdSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: ThrottleThreshold) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ThrottleThresholdRequiredCodeRule:
    message: str

    def check(self, item: ThrottleThreshold) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ThrottleThresholdCodePrefixRule:
    prefix: str

    def check(self, item: ThrottleThreshold) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ThrottleThresholdValidator:
    """Runs every rule of a throttle threshold."""

    rules: list[ThrottleThresholdRule]

    def validate(self, item: ThrottleThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ThrottleThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ThrottleThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_throttle_threshold_validator() -> ThrottleThresholdValidator:
    return ThrottleThresholdValidator(
        rules=[ThrottleThresholdRatioRangeRule(min=6.3, max=3662.3), ThrottleThresholdAllowedSummaryRule(allowed=["global", "seasonal", "adaptive"]), ThrottleThresholdNameLengthRule(max_length=32), ThrottleThresholdSampleRateRangeRule(min=3.4, max=2244.3), ThrottleThresholdRequiredCodeRule(message="throttle threshold needs a value"), ThrottleThresholdCodePrefixRule(prefix="REF")],
    )


class ThrottleThresholdStore(Protocol):
    """Keeps throttle thresholds by code."""

    def find(self, code: str) -> ThrottleThreshold | None: ...

    def save(self, item: ThrottleThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ThrottleThreshold]: ...


@dataclass
class MemoryThrottleThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ThrottleThreshold]
    order: list[str]

    def find(self, code: str) -> ThrottleThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ThrottleThreshold) -> None:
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

    def list(self) -> list[ThrottleThreshold]:
        out: list[ThrottleThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_throttle_threshold_store() -> ThrottleThresholdStore:
    return MemoryThrottleThresholdStore(items={}, order=[])


@dataclass
class CachedThrottleThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryThrottleThresholdStore
    entries: dict[str, ThrottleThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ThrottleThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ThrottleThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ThrottleThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ThrottleThreshold]:
        return self.inner.list()


def new_cached_throttle_threshold_store(
    inner: MemoryThrottleThresholdStore,
    ttl: int,
    clock: Clock,
) -> ThrottleThresholdStore:
    return CachedThrottleThresholdStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ThrottleThresholdQuery:
    """Selects throttle thresholds. Empty fields match all."""

    segment: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: ThrottleThreshold) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ThrottleThreshold]) -> list[ThrottleThreshold]:
        matched: list[ThrottleThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_throttle_thresholds(
    store: ThrottleThresholdStore,
    query: ThrottleThresholdQuery,
) -> list[ThrottleThreshold]:
    return query.apply(store.list())


class ThrottleThresholdAdjuster(Protocol):
    """One step of the throttle threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ThrottleThreshold, value: float) -> float: ...


@dataclass
class FlaggedThrottleThresholdAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ThrottleThreshold, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumThrottleThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ThrottleThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SegmentThrottleThresholdAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: ThrottleThreshold, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredThrottleThresholdAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ThrottleThreshold, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingThrottleThresholdAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ThrottleThreshold, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapThrottleThresholdAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ThrottleThreshold, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ThrottleThresholdEngine:
    """Runs the throttle threshold steps in order and keeps a trace of each."""

    steps: list[ThrottleThresholdAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ThrottleThreshold) -> float:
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

    def evaluate_all(self, items: list[ThrottleThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_throttle_threshold_engine(flags: Registry) -> ThrottleThresholdEngine:
    return ThrottleThresholdEngine(
        steps=[FlaggedThrottleThresholdAdjuster(flags=flags, flag="throttle-threshold-tiered", percent=4.1), MinimumThrottleThresholdAdjuster(minimum=16.4), SegmentThrottleThresholdAdjuster(factors={"central": 1.09}), TieredThrottleThresholdAdjuster(bounds=[2797.0, 3615.0, 7691.0, 7904.0], rates=[1.11, 0.92, 1.02, 1.01]), RoundingThrottleThresholdAdjuster(step=1.0), CapThrottleThresholdAdjuster(cap=28209.0)],
        trace=[],
        floor=3.0,
        ceiling=63591.1,
    )


@dataclass
class ThrottleThresholdWorkflow:
    """Moves throttle thresholds through their life cycle and keeps a journal of what it did."""

    store: ThrottleThresholdStore
    validator: ThrottleThresholdValidator
    clock: Clock
    journal: list[str]
    engine: ThrottleThresholdEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"throttle threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(ThrottleThresholdStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"throttle threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ThrottleThresholdStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"throttle threshold {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_throttle_threshold_workflow(
    store: ThrottleThresholdStore,
    clock: Clock,
    flags: Registry,
) -> ThrottleThresholdWorkflow:
    return ThrottleThresholdWorkflow(
        store=store,
        validator=default_throttle_threshold_validator(),
        clock=clock,
        journal=[],
        engine=default_throttle_threshold_engine(flags),
    )


def probe_throttle_threshold() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("throttle-threshold")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def throttle_threshold_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def summarize_sync_run_drafts_for_threshold(items: list[SyncRunDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_throttle_thresholds_from_draft(items: list[SyncRunDraft]) -> list[ThrottleThreshold]:
    out: list[ThrottleThreshold] = []
    for item in items:
        derived = new_throttle_threshold(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def summarize_throttle_threshold(item: ThrottleThreshold) -> str:
    return normalize_sync_run_draft_code(item.code)


def summarize_throttle_budgets_for_threshold(items: list[ThrottleBudget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_throttle_thresholds_from_budget(items: list[ThrottleBudget]) -> list[ThrottleThreshold]:
    out: list[ThrottleThreshold] = []
    for item in items:
        derived = new_throttle_threshold(item.code + "-copy", item.label())
        out.append(derived)
    return out


def resolve_throttle_threshold(item: ThrottleThreshold) -> str:
    return throttle_allocation_bucket(item.effective_volume())
