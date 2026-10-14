"""Primary budget milestones: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.budget.proposal.adaptive_budget_proposal import (
    AdaptiveBudgetProposal,
    classify_adaptive_budget_proposal,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PrimaryBudgetMilestoneStatus(StrEnum):
    """Where a primary budget milestone is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PrimaryBudgetMilestone:
    """A primary budget milestone. Its code is unique within a tenant."""

    code: str
    name: str
    segment: str
    threshold: float
    bytes_scanned: int
    duration_minutes: int
    row_count: int
    summary: str
    status: PrimaryBudgetMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryBudgetMilestoneStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PrimaryBudgetMilestoneStatus) -> bool:
        match self.status:
            case PrimaryBudgetMilestoneStatus.DRAFT:
                match next_:
                    case PrimaryBudgetMilestoneStatus.ACTIVE | PrimaryBudgetMilestoneStatus.CLOSED:
                        return True
                return False
            case PrimaryBudgetMilestoneStatus.PENDING:
                return next_ == PrimaryBudgetMilestoneStatus.SUSPENDED or next_ == PrimaryBudgetMilestoneStatus.CLOSED
            case PrimaryBudgetMilestoneStatus.ACTIVE:
                match next_:
                    case PrimaryBudgetMilestoneStatus.SUSPENDED | PrimaryBudgetMilestoneStatus.CLOSED:
                        return True
                return False
            case PrimaryBudgetMilestoneStatus.SUSPENDED:
                match next_:
                    case PrimaryBudgetMilestoneStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryBudgetMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary budget milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'primary budget milestone'} {self.code}"

    def weighted_load(self) -> float:
        return round(float(self.row_count) - self.threshold, 2)

    def copy(self) -> PrimaryBudgetMilestone:
        return PrimaryBudgetMilestone(
            code=self.code,
            name=self.name,
            segment=self.segment,
            threshold=self.threshold,
            bytes_scanned=self.bytes_scanned,
            duration_minutes=self.duration_minutes,
            row_count=self.row_count,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_primary_budget_milestone(code: str, name: str) -> PrimaryBudgetMilestone:
    """Starts a primary budget milestone in status draft."""
    return PrimaryBudgetMilestone(
        code=code,
        name=name,
        segment="",
        threshold=0.0,
        bytes_scanned=0,
        duration_minutes=0,
        row_count=0,
        summary="",
        status=PrimaryBudgetMilestoneStatus.DRAFT,
    )


class PrimaryBudgetMilestoneRule(Protocol):
    """A rule a primary budget milestone must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryBudgetMilestone) -> list[str]: ...


@dataclass
class PrimaryBudgetMilestoneCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryBudgetMilestone) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryBudgetMilestoneNameLengthRule:
    max_length: int

    def check(self, item: PrimaryBudgetMilestone) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryBudgetMilestoneBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryBudgetMilestone) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryBudgetMilestoneRowCountRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryBudgetMilestone) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class PrimaryBudgetMilestoneSegmentLengthRule:
    max_length: int

    def check(self, item: PrimaryBudgetMilestone) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryBudgetMilestoneValidator:
    """Runs every rule of a primary budget milestone."""

    rules: list[PrimaryBudgetMilestoneRule]

    def validate(self, item: PrimaryBudgetMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryBudgetMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryBudgetMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_budget_milestone_validator() -> PrimaryBudgetMilestoneValidator:
    return PrimaryBudgetMilestoneValidator(
        rules=[PrimaryBudgetMilestoneCodePrefixRule(prefix="X"), PrimaryBudgetMilestoneNameLengthRule(max_length=120), PrimaryBudgetMilestoneBytesScannedRangeRule(min=1000, max=86400), PrimaryBudgetMilestoneRowCountRangeRule(min=120, max=255), PrimaryBudgetMilestoneSegmentLengthRule(max_length=1000)],
    )


class PrimaryBudgetMilestoneStore(Protocol):
    """Keeps primary budget milestones by code."""

    def find(self, code: str) -> PrimaryBudgetMilestone | None: ...

    def save(self, item: PrimaryBudgetMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryBudgetMilestone]: ...


@dataclass
class MemoryPrimaryBudgetMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryBudgetMilestone]
    order: list[str]

    def find(self, code: str) -> PrimaryBudgetMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryBudgetMilestone) -> None:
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

    def list(self) -> list[PrimaryBudgetMilestone]:
        out: list[PrimaryBudgetMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_budget_milestone_store() -> PrimaryBudgetMilestoneStore:
    return MemoryPrimaryBudgetMilestoneStore(items={}, order=[])


@dataclass
class CachedPrimaryBudgetMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryBudgetMilestoneStore
    entries: dict[str, PrimaryBudgetMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryBudgetMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryBudgetMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryBudgetMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryBudgetMilestone]:
        return self.inner.list()


def new_cached_primary_budget_milestone_store(
    inner: MemoryPrimaryBudgetMilestoneStore,
    ttl: int,
    clock: Clock,
) -> PrimaryBudgetMilestoneStore:
    return CachedPrimaryBudgetMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryBudgetMilestoneQuery:
    """Selects primary budget milestones. Empty fields match all."""

    segment: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryBudgetMilestone) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryBudgetMilestone]) -> list[PrimaryBudgetMilestone]:
        matched: list[PrimaryBudgetMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_budget_milestones(
    store: PrimaryBudgetMilestoneStore,
    query: PrimaryBudgetMilestoneQuery,
) -> list[PrimaryBudgetMilestone]:
    return query.apply(store.list())


class PrimaryBudgetMilestoneAdjuster(Protocol):
    """One step of the primary budget milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryBudgetMilestone, value: float) -> float: ...


@dataclass
class FlaggedPrimaryBudgetMilestoneAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryBudgetMilestone, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapPrimaryBudgetMilestoneAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryBudgetMilestone, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SegmentPrimaryBudgetMilestoneAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: PrimaryBudgetMilestone, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumPrimaryBudgetMilestoneAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryBudgetMilestone, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentPrimaryBudgetMilestoneAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryBudgetMilestone, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingPrimaryBudgetMilestoneAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryBudgetMilestone, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PrimaryBudgetMilestoneEngine:
    """Runs the primary budget milestone steps in order and keeps a trace of each."""

    steps: list[PrimaryBudgetMilestoneAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PrimaryBudgetMilestone) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[PrimaryBudgetMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_primary_budget_milestone_engine(flags: Registry) -> PrimaryBudgetMilestoneEngine:
    return PrimaryBudgetMilestoneEngine(
        steps=[FlaggedPrimaryBudgetMilestoneAdjuster(flags=flags, flag="primary-budget-milestone-manual", percent=-2.4), CapPrimaryBudgetMilestoneAdjuster(cap=14863.0), SegmentPrimaryBudgetMilestoneAdjuster(factors={"north": 1.15}), MinimumPrimaryBudgetMilestoneAdjuster(minimum=39.2), PercentPrimaryBudgetMilestoneAdjuster(percent=-24.9), RoundingPrimaryBudgetMilestoneAdjuster(step=1.0)],
        trace=[],
        floor=4.0,
        ceiling=52156.6,
    )


@dataclass
class PrimaryBudgetMilestoneView:
    """How screens and exports show a primary budget milestone."""

    code: str
    name: str
    segment: str
    threshold: str
    bytes_scanned_text: str
    duration_minutes: str
    row_count: str
    summary: str
    status_label: str


def to_primary_budget_milestone_view(item: PrimaryBudgetMilestone) -> PrimaryBudgetMilestoneView:
    return PrimaryBudgetMilestoneView(
        code=truncate(item.code, 80),
        name=item.name,
        segment=item.segment,
        threshold=format(item.threshold, ".2f"),
        bytes_scanned_text=str(item.bytes_scanned),
        duration_minutes=str(item.duration_minutes),
        row_count=str(item.row_count),
        summary=truncate(item.summary, 64),
        status_label=f"{item.status}".upper(),
    )


def to_primary_budget_milestone_views(items: list[PrimaryBudgetMilestone]) -> list[PrimaryBudgetMilestoneView]:
    views: list[PrimaryBudgetMilestoneView] = []
    for item in items:
        views.append(to_primary_budget_milestone_view(item))
    return views


def sum_primary_budget_milestone_view(view: PrimaryBudgetMilestoneView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    parsed_duration_minutes = int(view.duration_minutes)
    return parsed_threshold + float(parsed_bytes_scanned) + float(parsed_duration_minutes)


@dataclass
class PrimaryBudgetMilestoneReport:
    """Totals of primary budget milestones by segment."""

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


def build_primary_budget_milestone_report(
    title: str,
    items: list[PrimaryBudgetMilestone],
    clock: Clock,
) -> PrimaryBudgetMilestoneReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryBudgetMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimaryBudgetMilestoneManager:
    """Moves primary budget milestones through their life cycle and keeps a journal of what it did."""

    store: PrimaryBudgetMilestoneStore
    validator: PrimaryBudgetMilestoneValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryBudgetMilestoneEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary budget milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryBudgetMilestoneStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary budget milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryBudgetMilestoneStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary budget milestone {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_primary_budget_milestone_manager(
    store: PrimaryBudgetMilestoneStore,
    clock: Clock,
    flags: Registry,
) -> PrimaryBudgetMilestoneManager:
    return PrimaryBudgetMilestoneManager(
        store=store,
        validator=default_primary_budget_milestone_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_budget_milestone_engine(flags),
    )


def primary_budget_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 60953.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 60953.0:
            break
        spent += amount
        accepted += 1
    return accepted


def primary_budget_milestone_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_primary_budget_milestone() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-budget-milestone")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_primary_budget_milestone_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_adaptive_budget_proposals_for_milestone(items: list[AdaptiveBudgetProposal]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_primary_budget_milestones_from_proposal(
    items: list[AdaptiveBudgetProposal],
) -> list[PrimaryBudgetMilestone]:
    out: list[PrimaryBudgetMilestone] = []
    for item in items:
        derived = new_primary_budget_milestone(item.code + "-next", item.label())
        out.append(derived)
    return out


def project_primary_budget_milestone(item: PrimaryBudgetMilestone) -> str:
    return classify_adaptive_budget_proposal(item.weighted_load())
