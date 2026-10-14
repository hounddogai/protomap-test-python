"""Expectation checkpoints: the record, its validation rules, stores, calculation, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.rule_set.digest.adaptive_rule_set_draft import classify_adaptive_rule_set_draft
from acme_data.domains.quality.rule_set.digest.global_rule_set_forecast import GlobalRuleSetForecast
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ExpectationCheckpointStatus(StrEnum):
    """Where a expectation checkpoint is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ExpectationCheckpoint:
    """The record of a expectation checkpoint and its current status."""

    code: str
    title: str
    segment: str
    priority: int
    locale: str
    channel: str
    notes: str
    currency: str
    ends_at: int
    freshness_hours: int
    status: ExpectationCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExpectationCheckpointStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ExpectationCheckpointStatus) -> bool:
        match self.status:
            case ExpectationCheckpointStatus.OPEN:
                return next_ == ExpectationCheckpointStatus.REOPENED or next_ == ExpectationCheckpointStatus.ARCHIVED
            case ExpectationCheckpointStatus.IN_REVIEW:
                match next_:
                    case ExpectationCheckpointStatus.REOPENED | ExpectationCheckpointStatus.ARCHIVED:
                        return True
                return False
            case ExpectationCheckpointStatus.RESOLVED:
                match next_:
                    case ExpectationCheckpointStatus.REOPENED | ExpectationCheckpointStatus.ARCHIVED:
                        return True
                return False
            case ExpectationCheckpointStatus.REOPENED:
                return next_ == ExpectationCheckpointStatus.ARCHIVED
        return False

    def move_to(self, next_: ExpectationCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"expectation checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'expectation checkpoint'} {self.code}"

    def net_load(self) -> float:
        return round(float(self.freshness_hours) - float(self.priority), 2)

    def copy(self) -> ExpectationCheckpoint:
        return ExpectationCheckpoint(
            code=self.code,
            title=self.title,
            segment=self.segment,
            priority=self.priority,
            locale=self.locale,
            channel=self.channel,
            notes=self.notes,
            currency=self.currency,
            ends_at=self.ends_at,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_expectation_checkpoint(code: str, title: str) -> ExpectationCheckpoint:
    """Starts a expectation checkpoint in status open."""
    return ExpectationCheckpoint(
        code=code,
        title=title,
        segment="",
        priority=0,
        locale="",
        channel="",
        notes="",
        currency="",
        ends_at=0,
        freshness_hours=0,
        status=ExpectationCheckpointStatus.OPEN,
    )


class ExpectationCheckpointRule(Protocol):
    """A rule a expectation checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: ExpectationCheckpoint) -> list[str]: ...


@dataclass
class ExpectationCheckpointSegmentLengthRule:
    max_length: int

    def check(self, item: ExpectationCheckpoint) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExpectationCheckpointCodeLengthRule:
    max_length: int

    def check(self, item: ExpectationCheckpoint) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExpectationCheckpointEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: ExpectationCheckpoint) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class ExpectationCheckpointValidator:
    """Runs every rule of a expectation checkpoint."""

    rules: list[ExpectationCheckpointRule]

    def validate(self, item: ExpectationCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExpectationCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExpectationCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_expectation_checkpoint_validator() -> ExpectationCheckpointValidator:
    return ExpectationCheckpointValidator(
        rules=[ExpectationCheckpointSegmentLengthRule(max_length=86400), ExpectationCheckpointCodeLengthRule(max_length=80), ExpectationCheckpointEndsAtRangeRule(min=16, max=120)],
    )


class ExpectationCheckpointStore(Protocol):
    """Keeps expectation checkpoints by code."""

    def find(self, code: str) -> ExpectationCheckpoint | None: ...

    def save(self, item: ExpectationCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExpectationCheckpoint]: ...


@dataclass
class MemoryExpectationCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExpectationCheckpoint]
    order: list[str]

    def find(self, code: str) -> ExpectationCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExpectationCheckpoint) -> None:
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

    def list(self) -> list[ExpectationCheckpoint]:
        out: list[ExpectationCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_expectation_checkpoint_store() -> ExpectationCheckpointStore:
    return MemoryExpectationCheckpointStore(items={}, order=[])


@dataclass
class CachedExpectationCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExpectationCheckpointStore
    entries: dict[str, ExpectationCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExpectationCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExpectationCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExpectationCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExpectationCheckpoint]:
        return self.inner.list()


def new_cached_expectation_checkpoint_store(
    inner: MemoryExpectationCheckpointStore,
    ttl: int,
    clock: Clock,
) -> ExpectationCheckpointStore:
    return CachedExpectationCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ExpectationCheckpointQuery:
    """Selects expectation checkpoints. Empty fields match all."""

    segment: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExpectationCheckpoint) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExpectationCheckpoint]) -> list[ExpectationCheckpoint]:
        matched: list[ExpectationCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_expectation_checkpoints(
    store: ExpectationCheckpointStore,
    query: ExpectationCheckpointQuery,
) -> list[ExpectationCheckpoint]:
    return query.apply(store.list())


class ExpectationCheckpointFactor(Protocol):
    """One step of the expectation checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExpectationCheckpoint, value: float) -> float: ...


@dataclass
class SegmentExpectationCheckpointAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: ExpectationCheckpoint, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedExpectationCheckpointAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExpectationCheckpoint, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingExpectationCheckpointAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExpectationCheckpoint, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ExpectationCheckpointEngine:
    """Runs the expectation checkpoint steps in order and keeps a trace of each."""

    steps: list[ExpectationCheckpointFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ExpectationCheckpoint) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExpectationCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_expectation_checkpoint_engine(flags: Registry) -> ExpectationCheckpointEngine:
    return ExpectationCheckpointEngine(
        steps=[SegmentExpectationCheckpointAdjuster(factors={"central": 1.29}), FlaggedExpectationCheckpointAdjuster(flags=flags, flag="expectation-checkpoint-fallback", percent=3.3), RoundingExpectationCheckpointAdjuster(step=1.0)],
        trace=[],
        floor=4.9,
        ceiling=53398.9,
    )


@dataclass
class ExpectationCheckpointReport:
    """Totals of expectation checkpoints by segment."""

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


def build_expectation_checkpoint_report(
    title: str,
    items: list[ExpectationCheckpoint],
    clock: Clock,
) -> ExpectationCheckpointReport:
    groups: dict[str, list[ExpectationCheckpoint]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ExpectationCheckpoint] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_load()), 2)
        counts[key] = len(members)
    return ExpectationCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_expectation_checkpoint(score: float) -> str:
    """Names the band a expectation checkpoint score falls in."""
    if score < 15.0:
        return "elevated"
    if score < 62.7:
        return "critical"
    return "watch"


def expectation_checkpoint_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def expectation_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.32
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_expectation_checkpoint_code(code: str) -> str:
    """Puts a expectation checkpoint code in its canonical EC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("EC-"):
        return clean
    return f"EC-{clean.replace(' ', '-')}"


def summarize_global_rule_set_forecasts_for_checkpoint(items: list[GlobalRuleSetForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_expectation_checkpoints_from_forecast(items: list[GlobalRuleSetForecast]) -> list[ExpectationCheckpoint]:
    out: list[ExpectationCheckpoint] = []
    for item in items:
        derived = new_expectation_checkpoint(item.code + "-copy", item.label())
        out.append(derived)
    return out


def balance_expectation_checkpoint(item: ExpectationCheckpoint) -> str:
    return classify_adaptive_rule_set_draft(item.net_load())
