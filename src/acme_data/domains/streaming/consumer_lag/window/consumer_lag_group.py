"""Consumer lag groups: the record, its validation rules, stores, calculation, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.dead_letter.audit.dead_letter_audit import DeadLetterAudit
from acme_data.domains.streaming.dead_letter.audit.seasonal_dead_letter_request import (
    seasonal_dead_letter_request_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ConsumerLagGroupStatus(StrEnum):
    """Where a consumer lag group is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ConsumerLagGroup:
    """A consumer lag group. Its code is unique within a tenant."""

    code: str
    label: str
    description: str
    sample_rate: float
    segment: str
    phone: str
    source: str
    status: ConsumerLagGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsumerLagGroupStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ConsumerLagGroupStatus) -> bool:
        match self.status:
            case ConsumerLagGroupStatus.NEW:
                return next_ == ConsumerLagGroupStatus.RUNNING or next_ == ConsumerLagGroupStatus.DONE
            case ConsumerLagGroupStatus.QUEUED:
                match next_:
                    case ConsumerLagGroupStatus.RUNNING | ConsumerLagGroupStatus.FAILED:
                        return True
                return False
            case ConsumerLagGroupStatus.RUNNING:
                return next_ == ConsumerLagGroupStatus.DONE or next_ == ConsumerLagGroupStatus.FAILED
            case ConsumerLagGroupStatus.DONE:
                return next_ == ConsumerLagGroupStatus.FAILED
        return False

    def move_to(self, next_: ConsumerLagGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consumer lag group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def measured_value(self) -> float:
        return self.sample_rate

    def copy(self) -> ConsumerLagGroup:
        return ConsumerLagGroup(
            code=self.code,
            label=self.label,
            description=self.description,
            sample_rate=self.sample_rate,
            segment=self.segment,
            phone=self.phone,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_consumer_lag_group(code: str, label: str) -> ConsumerLagGroup:
    """Starts a consumer lag group in status new."""
    return ConsumerLagGroup(
        code=code,
        label=label,
        description="",
        sample_rate=0.0,
        segment="",
        phone="",
        source="",
        status=ConsumerLagGroupStatus.NEW,
    )


class ConsumerLagGroupRule(Protocol):
    """A rule a consumer lag group must pass. Check returns its problems, or none."""

    def check(self, item: ConsumerLagGroup) -> list[str]: ...


@dataclass
class ConsumerLagGroupCodeLengthRule:
    max_length: int

    def check(self, item: ConsumerLagGroup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsumerLagGroupAllowedSourceRule:
    allowed: list[str]

    def check(self, item: ConsumerLagGroup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.source) in self.allowed:
            return [f"source {item.source} is above maximum"]
        return []


@dataclass
class ConsumerLagGroupRequiredSegmentRule:
    message: str

    def check(self, item: ConsumerLagGroup) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsumerLagGroupSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: ConsumerLagGroup) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class ConsumerLagGroupCodePrefixRule:
    prefix: str

    def check(self, item: ConsumerLagGroup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ConsumerLagGroupSegmentLengthRule:
    max_length: int

    def check(self, item: ConsumerLagGroup) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsumerLagGroupValidator:
    """Runs every rule of a consumer lag group."""

    rules: list[ConsumerLagGroupRule]

    def validate(self, item: ConsumerLagGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ConsumerLagGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsumerLagGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consumer_lag_group_validator() -> ConsumerLagGroupValidator:
    return ConsumerLagGroupValidator(
        rules=[ConsumerLagGroupCodeLengthRule(max_length=80), ConsumerLagGroupAllowedSourceRule(allowed=["weighted", "default"]), ConsumerLagGroupRequiredSegmentRule(message="consumer lag group needs this field"), ConsumerLagGroupSampleRateRangeRule(min=8.5, max=3141.5), ConsumerLagGroupCodePrefixRule(prefix="OPS"), ConsumerLagGroupSegmentLengthRule(max_length=1000)],
    )


class ConsumerLagGroupStore(Protocol):
    """Keeps consumer lag groups by code."""

    def find(self, code: str) -> ConsumerLagGroup | None: ...

    def save(self, item: ConsumerLagGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsumerLagGroup]: ...


@dataclass
class MemoryConsumerLagGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsumerLagGroup]
    order: list[str]

    def find(self, code: str) -> ConsumerLagGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsumerLagGroup) -> None:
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

    def list(self) -> list[ConsumerLagGroup]:
        out: list[ConsumerLagGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consumer_lag_group_store() -> ConsumerLagGroupStore:
    return MemoryConsumerLagGroupStore(items={}, order=[])


@dataclass
class CachedConsumerLagGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsumerLagGroupStore
    entries: dict[str, ConsumerLagGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsumerLagGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsumerLagGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsumerLagGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsumerLagGroup]:
        return self.inner.list()


def new_cached_consumer_lag_group_store(
    inner: MemoryConsumerLagGroupStore,
    ttl: int,
    clock: Clock,
) -> ConsumerLagGroupStore:
    return CachedConsumerLagGroupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConsumerLagGroupQuery:
    """Selects consumer lag groups. Empty fields match all."""

    segment: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: ConsumerLagGroup) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsumerLagGroup]) -> list[ConsumerLagGroup]:
        matched: list[ConsumerLagGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consumer_lag_groups(store: ConsumerLagGroupStore, query: ConsumerLagGroupQuery) -> list[ConsumerLagGroup]:
    return query.apply(store.list())


class ConsumerLagGroupFactor(Protocol):
    """One step of the consumer lag group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConsumerLagGroup, value: float) -> float: ...


@dataclass
class RoundingConsumerLagGroupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ConsumerLagGroup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentConsumerLagGroupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ConsumerLagGroup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumConsumerLagGroupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ConsumerLagGroup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SegmentConsumerLagGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: ConsumerLagGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapConsumerLagGroupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ConsumerLagGroup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ConsumerLagGroupEngine:
    """Runs the consumer lag group steps in order and keeps a trace of each."""

    steps: list[ConsumerLagGroupFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ConsumerLagGroup) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ConsumerLagGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_consumer_lag_group_engine() -> ConsumerLagGroupEngine:
    return ConsumerLagGroupEngine(
        steps=[RoundingConsumerLagGroupAdjuster(step=0.5), PercentConsumerLagGroupAdjuster(percent=12.2), MinimumConsumerLagGroupAdjuster(minimum=40.1), SegmentConsumerLagGroupAdjuster(factors={"west": 0.98, "retail": 0.77, "online": 1.19}), CapConsumerLagGroupAdjuster(cap=43399.0)],
        trace=[],
        floor=2.9,
        ceiling=7440.3,
    )


@dataclass
class ConsumerLagGroupReport:
    """Totals of consumer lag groups by segment."""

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


def build_consumer_lag_group_report(
    title: str,
    items: list[ConsumerLagGroup],
    clock: Clock,
) -> ConsumerLagGroupReport:
    groups: dict[str, list[ConsumerLagGroup]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ConsumerLagGroup] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return ConsumerLagGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_consumer_lag_group_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def consumer_lag_group_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.37
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def consumer_lag_group_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 68825.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 68825.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_consumer_lag_group_code(code: str) -> str:
    """Puts a consumer lag group code in its canonical CLG- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CLG-"):
        return clean
    return f"CLG-{clean.replace(' ', '-')}"


def summarize_dead_letter_audits_for_group(items: list[DeadLetterAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_consumer_lag_groups_from_audit(items: list[DeadLetterAudit]) -> list[ConsumerLagGroup]:
    out: list[ConsumerLagGroup] = []
    for item in items:
        derived = new_consumer_lag_group(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def derive_consumer_lag_group(item: ConsumerLagGroup) -> str:
    return seasonal_dead_letter_request_bucket(item.measured_value())
