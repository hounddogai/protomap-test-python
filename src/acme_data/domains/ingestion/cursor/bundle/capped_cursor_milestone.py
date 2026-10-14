"""Capped cursor milestones: the record, its validation rules, stores, calculation, views, reports, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.backfill.claim.global_backfill_claim import GlobalBackfillClaim
from acme_data.domains.ingestion.backfill.claim.rolling_backfill_claim import rolling_backfill_claim_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedCursorMilestoneStatus(StrEnum):
    """Where a capped cursor milestone is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class CappedCursorMilestone:
    """A capped cursor milestone. Its code is unique within a tenant."""

    code: str
    name: str
    floor_value: float
    summary: str
    starts_at: int
    status: CappedCursorMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedCursorMilestoneStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: CappedCursorMilestoneStatus) -> bool:
        match self.status:
            case CappedCursorMilestoneStatus.CREATED:
                match next_:
                    case CappedCursorMilestoneStatus.VALIDATED | CappedCursorMilestoneStatus.RETIRED:
                        return True
                return False
            case CappedCursorMilestoneStatus.VALIDATED:
                match next_:
                    case CappedCursorMilestoneStatus.PUBLISHED | CappedCursorMilestoneStatus.RETIRED:
                        return True
                return False
            case CappedCursorMilestoneStatus.PUBLISHED:
                match next_:
                    case CappedCursorMilestoneStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedCursorMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped cursor milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def net_total(self) -> float:
        return round(float(self.starts_at) - self.floor_value, 2)

    def copy(self) -> CappedCursorMilestone:
        return CappedCursorMilestone(
            code=self.code,
            name=self.name,
            floor_value=self.floor_value,
            summary=self.summary,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_capped_cursor_milestone(code: str, name: str) -> CappedCursorMilestone:
    """Starts a capped cursor milestone in status created."""
    return CappedCursorMilestone(
        code=code,
        name=name,
        floor_value=0.0,
        summary="",
        starts_at=0,
        status=CappedCursorMilestoneStatus.CREATED,
    )


class CappedCursorMilestoneRule(Protocol):
    """A rule a capped cursor milestone must pass. Check returns its problems, or none."""

    def check(self, item: CappedCursorMilestone) -> list[str]: ...


@dataclass
class CappedCursorMilestoneRequiredCodeRule:
    message: str

    def check(self, item: CappedCursorMilestone) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedCursorMilestoneAllowedSummaryRule:
    allowed: list[str]

    def check(self, item: CappedCursorMilestone) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.summary) in self.allowed:
            return [f"summary {item.summary} is above maximum"]
        return []


@dataclass
class CappedCursorMilestoneFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: CappedCursorMilestone) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class CappedCursorMilestoneValidator:
    """Runs every rule of a capped cursor milestone."""

    rules: list[CappedCursorMilestoneRule]

    def validate(self, item: CappedCursorMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedCursorMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedCursorMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_cursor_milestone_validator() -> CappedCursorMilestoneValidator:
    return CappedCursorMilestoneValidator(
        rules=[CappedCursorMilestoneRequiredCodeRule(message="capped cursor milestone needs a value"), CappedCursorMilestoneAllowedSummaryRule(allowed=[]), CappedCursorMilestoneFloorValueRangeRule(min=3.8, max=846.3)],
    )


class CappedCursorMilestoneStore(Protocol):
    """Keeps capped cursor milestones by code."""

    def find(self, code: str) -> CappedCursorMilestone | None: ...

    def save(self, item: CappedCursorMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedCursorMilestone]: ...


@dataclass
class MemoryCappedCursorMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedCursorMilestone]
    order: list[str]

    def find(self, code: str) -> CappedCursorMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedCursorMilestone) -> None:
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

    def list(self) -> list[CappedCursorMilestone]:
        out: list[CappedCursorMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_cursor_milestone_store() -> CappedCursorMilestoneStore:
    return MemoryCappedCursorMilestoneStore(items={}, order=[])


@dataclass
class CachedCappedCursorMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedCursorMilestoneStore
    entries: dict[str, CappedCursorMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedCursorMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedCursorMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedCursorMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedCursorMilestone]:
        return self.inner.list()


def new_cached_capped_cursor_milestone_store(
    inner: MemoryCappedCursorMilestoneStore,
    ttl: int,
    clock: Clock,
) -> CappedCursorMilestoneStore:
    return CachedCappedCursorMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedCursorMilestoneQuery:
    """Selects capped cursor milestones. Empty fields match all."""

    name: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedCursorMilestone) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedCursorMilestone]) -> list[CappedCursorMilestone]:
        matched: list[CappedCursorMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_cursor_milestones(
    store: CappedCursorMilestoneStore,
    query: CappedCursorMilestoneQuery,
) -> list[CappedCursorMilestone]:
    return query.apply(store.list())


class CappedCursorMilestoneAdjuster(Protocol):
    """One step of the capped cursor milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedCursorMilestone, value: float) -> float: ...


@dataclass
class FlaggedCappedCursorMilestoneAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedCursorMilestone, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumCappedCursorMilestoneAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedCursorMilestone, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class NameCappedCursorMilestoneAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: CappedCursorMilestone, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentCappedCursorMilestoneAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedCursorMilestone, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingCappedCursorMilestoneAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedCursorMilestone, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapCappedCursorMilestoneAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedCursorMilestone, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CappedCursorMilestoneEngine:
    """Runs the capped cursor milestone steps in order and keeps a trace of each."""

    steps: list[CappedCursorMilestoneAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CappedCursorMilestone) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedCursorMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_capped_cursor_milestone_engine(flags: Registry) -> CappedCursorMilestoneEngine:
    return CappedCursorMilestoneEngine(
        steps=[FlaggedCappedCursorMilestoneAdjuster(flags=flags, flag="capped-cursor-milestone-adaptive", percent=-3.9), MinimumCappedCursorMilestoneAdjuster(minimum=34.3), NameCappedCursorMilestoneAdjuster(factors={"west": 1.11}), PercentCappedCursorMilestoneAdjuster(percent=9.8), RoundingCappedCursorMilestoneAdjuster(step=0.25), CapCappedCursorMilestoneAdjuster(cap=49301.0)],
        trace=[],
        floor=4.7,
        ceiling=50321.3,
    )


@dataclass
class CappedCursorMilestoneView:
    """How screens and exports show a capped cursor milestone."""

    code: str
    name: str
    floor_value: str
    summary: str
    starts_at_text: str
    status_label: str


def to_capped_cursor_milestone_view(item: CappedCursorMilestone) -> CappedCursorMilestoneView:
    return CappedCursorMilestoneView(
        code=item.code,
        name=item.name,
        floor_value=format(item.floor_value, ".2f"),
        summary=item.summary,
        starts_at_text=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_capped_cursor_milestone_views(items: list[CappedCursorMilestone]) -> list[CappedCursorMilestoneView]:
    views: list[CappedCursorMilestoneView] = []
    for item in items:
        views.append(to_capped_cursor_milestone_view(item))
    return views


def sum_capped_cursor_milestone_view(view: CappedCursorMilestoneView) -> float:
    parsed_floor_value = float(view.floor_value)
    parsed_starts_at = int(view.starts_at_text)
    return parsed_floor_value + float(parsed_starts_at)


@dataclass
class CappedCursorMilestoneReport:
    """Totals of capped cursor milestones by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_capped_cursor_milestone_report(
    title: str,
    items: list[CappedCursorMilestone],
    clock: Clock,
) -> CappedCursorMilestoneReport:
    groups: dict[str, list[CappedCursorMilestone]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CappedCursorMilestone] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_total()), 2)
        counts[key] = len(members)
    return CappedCursorMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def capped_cursor_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 87061.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 87061.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_capped_cursor_milestone_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_global_backfill_claims_for_milestone(items: list[GlobalBackfillClaim]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_capped_cursor_milestones_from_claim(items: list[GlobalBackfillClaim]) -> list[CappedCursorMilestone]:
    out: list[CappedCursorMilestone] = []
    for item in items:
        derived = new_capped_cursor_milestone(item.code + "-next", item.label())
        out.append(derived)
    return out


def merge_capped_cursor_milestone(item: CappedCursorMilestone) -> str:
    return rolling_backfill_claim_bucket(item.net_total())
