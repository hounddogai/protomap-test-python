"""Masking rule schedules: the record, its validation rules, stores, calculation, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.masking_rule.summary.capped_masking_rule_budget import (
    CappedMaskingRuleBudget,
    capped_masking_rule_budget_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class MaskingRuleScheduleStatus(StrEnum):
    """Where a masking rule schedule is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class MaskingRuleSchedule:
    """A masking rule schedule as the masking rule team keeps it."""

    code: str
    name: str
    label: str
    rate: float
    region: str
    version: int
    approved: bool
    job_id: str
    archived: bool
    status: MaskingRuleScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MaskingRuleScheduleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: MaskingRuleScheduleStatus) -> bool:
        match self.status:
            case MaskingRuleScheduleStatus.OPEN:
                return next_ == MaskingRuleScheduleStatus.IN_REVIEW or next_ == MaskingRuleScheduleStatus.REOPENED
            case MaskingRuleScheduleStatus.IN_REVIEW:
                return next_ == MaskingRuleScheduleStatus.REOPENED
            case MaskingRuleScheduleStatus.RESOLVED:
                return next_ == MaskingRuleScheduleStatus.REOPENED
            case MaskingRuleScheduleStatus.REOPENED:
                return next_ == MaskingRuleScheduleStatus.ARCHIVED
        return False

    def move_to(self, next_: MaskingRuleScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"masking rule schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.name}"

    def effective_volume(self) -> float:
        return round(float(self.version) - self.rate, 2)

    def copy(self) -> MaskingRuleSchedule:
        return MaskingRuleSchedule(
            code=self.code,
            name=self.name,
            label=self.label,
            rate=self.rate,
            region=self.region,
            version=self.version,
            approved=self.approved,
            job_id=self.job_id,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_masking_rule_schedule(code: str, name: str) -> MaskingRuleSchedule:
    """Starts a masking rule schedule in status open."""
    return MaskingRuleSchedule(
        code=code,
        name=name,
        label="",
        rate=0.0,
        region="",
        version=0,
        approved=False,
        job_id="",
        archived=False,
        status=MaskingRuleScheduleStatus.OPEN,
    )


class MaskingRuleScheduleRule(Protocol):
    """A rule a masking rule schedule must pass. Check returns its problems, or none."""

    def check(self, item: MaskingRuleSchedule) -> list[str]: ...


@dataclass
class MaskingRuleScheduleAllowedNameRule:
    allowed: list[str]

    def check(self, item: MaskingRuleSchedule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is blocked"]
        return []


@dataclass
class MaskingRuleScheduleRequiredCodeRule:
    message: str

    def check(self, item: MaskingRuleSchedule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class MaskingRuleScheduleRequiredLabelRule:
    message: str

    def check(self, item: MaskingRuleSchedule) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class MaskingRuleScheduleRequiredRegionRule:
    message: str

    def check(self, item: MaskingRuleSchedule) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class MaskingRuleScheduleCodePrefixRule:
    prefix: str

    def check(self, item: MaskingRuleSchedule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class MaskingRuleScheduleValidator:
    """Runs every rule of a masking rule schedule."""

    rules: list[MaskingRuleScheduleRule]

    def validate(self, item: MaskingRuleSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MaskingRuleSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MaskingRuleSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_masking_rule_schedule_validator() -> MaskingRuleScheduleValidator:
    return MaskingRuleScheduleValidator(
        rules=[MaskingRuleScheduleAllowedNameRule(allowed=["manual", "lenient"]), MaskingRuleScheduleRequiredCodeRule(message="masking rule schedule needs this field"), MaskingRuleScheduleRequiredLabelRule(message="masking rule schedule needs an entry"), MaskingRuleScheduleRequiredRegionRule(message="masking rule schedule needs a value"), MaskingRuleScheduleCodePrefixRule(prefix="Q")],
    )


class MaskingRuleScheduleStore(Protocol):
    """Keeps masking rule schedules by code."""

    def find(self, code: str) -> MaskingRuleSchedule | None: ...

    def save(self, item: MaskingRuleSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MaskingRuleSchedule]: ...


@dataclass
class MemoryMaskingRuleScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MaskingRuleSchedule]
    order: list[str]

    def find(self, code: str) -> MaskingRuleSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MaskingRuleSchedule) -> None:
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

    def list(self) -> list[MaskingRuleSchedule]:
        out: list[MaskingRuleSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_masking_rule_schedule_store() -> MaskingRuleScheduleStore:
    return MemoryMaskingRuleScheduleStore(items={}, order=[])


@dataclass
class CachedMaskingRuleScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMaskingRuleScheduleStore
    entries: dict[str, MaskingRuleSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MaskingRuleSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MaskingRuleSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MaskingRuleSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MaskingRuleSchedule]:
        return self.inner.list()


def new_cached_masking_rule_schedule_store(
    inner: MemoryMaskingRuleScheduleStore,
    ttl: int,
    clock: Clock,
) -> MaskingRuleScheduleStore:
    return CachedMaskingRuleScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class MaskingRuleScheduleQuery:
    """Selects masking rule schedules. Empty fields match all."""

    region: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: MaskingRuleSchedule) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MaskingRuleSchedule]) -> list[MaskingRuleSchedule]:
        matched: list[MaskingRuleSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_masking_rule_schedules(
    store: MaskingRuleScheduleStore,
    query: MaskingRuleScheduleQuery,
) -> list[MaskingRuleSchedule]:
    return query.apply(store.list())


class MaskingRuleScheduleFactor(Protocol):
    """One step of the masking rule schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MaskingRuleSchedule, value: float) -> float: ...


@dataclass
class FlaggedMaskingRuleScheduleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MaskingRuleSchedule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredMaskingRuleScheduleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MaskingRuleSchedule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingMaskingRuleScheduleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MaskingRuleSchedule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapMaskingRuleScheduleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MaskingRuleSchedule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RegionMaskingRuleScheduleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: MaskingRuleSchedule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MaskingRuleScheduleEngine:
    """Runs the masking rule schedule steps in order and keeps a trace of each."""

    steps: list[MaskingRuleScheduleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: MaskingRuleSchedule) -> float:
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

    def evaluate_all(self, items: list[MaskingRuleSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_masking_rule_schedule_engine(flags: Registry) -> MaskingRuleScheduleEngine:
    return MaskingRuleScheduleEngine(
        steps=[FlaggedMaskingRuleScheduleAdjuster(flags=flags, flag="masking-rule-schedule-seasonal", percent=1.2), TieredMaskingRuleScheduleAdjuster(bounds=[3055.0, 8975.0, 9291.0], rates=[0.92, 1.04, 1.08]), RoundingMaskingRuleScheduleAdjuster(step=0.1), CapMaskingRuleScheduleAdjuster(cap=38658.0), RegionMaskingRuleScheduleAdjuster(factors={"west": 1.2, "retail": 0.82})],
        trace=[],
        floor=2.9,
        ceiling=30802.5,
    )


@dataclass
class MaskingRuleScheduleReport:
    """Totals of masking rule schedules by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_masking_rule_schedule_report(
    title: str,
    items: list[MaskingRuleSchedule],
    clock: Clock,
) -> MaskingRuleScheduleReport:
    groups: dict[str, list[MaskingRuleSchedule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[MaskingRuleSchedule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_volume()), 2)
        counts[key] = len(members)
    return MaskingRuleScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def masking_rule_schedule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 8664.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 8664.0:
            break
        spent += amount
        accepted += 1
    return accepted


def masking_rule_schedule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def summarize_capped_masking_rule_budgets_for_schedule(items: list[CappedMaskingRuleBudget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_masking_rule_schedules_from_budget(items: list[CappedMaskingRuleBudget]) -> list[MaskingRuleSchedule]:
    out: list[MaskingRuleSchedule] = []
    for item in items:
        derived = new_masking_rule_schedule(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def merge_masking_rule_schedule(item: MaskingRuleSchedule) -> str:
    return capped_masking_rule_budget_bucket(item.effective_volume())
