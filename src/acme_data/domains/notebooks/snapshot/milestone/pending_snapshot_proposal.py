"""Pending snapshot proposals: the record, its validation rules, stores, calculation, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.snapshot.agreement.batched_snapshot_agreement import (
    classify_batched_snapshot_agreement,
)
from acme_data.domains.notebooks.snapshot.agreement.scheduled_snapshot_preference import ScheduledSnapshotPreference
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class PendingSnapshotProposalStatus(StrEnum):
    """Where a pending snapshot proposal is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PendingSnapshotProposal:
    """One pending snapshot proposal, with what the planners need to act on it."""

    code: str
    title: str
    label: str
    maximum: float
    row_count: int
    drift: float
    model_id: str
    status: PendingSnapshotProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingSnapshotProposalStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PendingSnapshotProposalStatus) -> bool:
        match self.status:
            case PendingSnapshotProposalStatus.PLANNED:
                return next_ == PendingSnapshotProposalStatus.IN_PROGRESS or next_ == PendingSnapshotProposalStatus.CANCELLED
            case PendingSnapshotProposalStatus.SCHEDULED:
                return next_ == PendingSnapshotProposalStatus.CANCELLED
            case PendingSnapshotProposalStatus.IN_PROGRESS:
                match next_:
                    case PendingSnapshotProposalStatus.COMPLETED | PendingSnapshotProposalStatus.CANCELLED:
                        return True
                return False
            case PendingSnapshotProposalStatus.COMPLETED:
                return next_ == PendingSnapshotProposalStatus.CANCELLED
        return False

    def move_to(self, next_: PendingSnapshotProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending snapshot proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.title})"

    def net_volume(self) -> float:
        return round(float(self.row_count) + self.drift, 2)

    def copy(self) -> PendingSnapshotProposal:
        return PendingSnapshotProposal(
            code=self.code,
            title=self.title,
            label=self.label,
            maximum=self.maximum,
            row_count=self.row_count,
            drift=self.drift,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_pending_snapshot_proposal(code: str, title: str) -> PendingSnapshotProposal:
    """Starts a pending snapshot proposal in status planned."""
    return PendingSnapshotProposal(
        code=code,
        title=title,
        label="",
        maximum=0.0,
        row_count=0,
        drift=0.0,
        model_id="",
        status=PendingSnapshotProposalStatus.PLANNED,
    )


class PendingSnapshotProposalRule(Protocol):
    """A rule a pending snapshot proposal must pass. Check returns its problems, or none."""

    def check(self, item: PendingSnapshotProposal) -> list[str]: ...


@dataclass
class PendingSnapshotProposalDriftRangeRule:
    min: float
    max: float

    def check(self, item: PendingSnapshotProposal) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class PendingSnapshotProposalTitleLengthRule:
    max_length: int

    def check(self, item: PendingSnapshotProposal) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingSnapshotProposalRowCountRangeRule:
    min: int
    max: int

    def check(self, item: PendingSnapshotProposal) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class PendingSnapshotProposalRequiredModelIdRule:
    message: str

    def check(self, item: PendingSnapshotProposal) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingSnapshotProposalCodePrefixRule:
    prefix: str

    def check(self, item: PendingSnapshotProposal) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingSnapshotProposalValidator:
    """Runs every rule of a pending snapshot proposal."""

    rules: list[PendingSnapshotProposalRule]

    def validate(self, item: PendingSnapshotProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingSnapshotProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingSnapshotProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_snapshot_proposal_validator() -> PendingSnapshotProposalValidator:
    return PendingSnapshotProposalValidator(
        rules=[PendingSnapshotProposalDriftRangeRule(min=3.9, max=822.5), PendingSnapshotProposalTitleLengthRule(max_length=3600), PendingSnapshotProposalRowCountRangeRule(min=16, max=86400), PendingSnapshotProposalRequiredModelIdRule(message="pending snapshot proposal needs this field"), PendingSnapshotProposalCodePrefixRule(prefix="ACM")],
    )


class PendingSnapshotProposalStore(Protocol):
    """Keeps pending snapshot proposals by code."""

    def find(self, code: str) -> PendingSnapshotProposal | None: ...

    def save(self, item: PendingSnapshotProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingSnapshotProposal]: ...


@dataclass
class MemoryPendingSnapshotProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingSnapshotProposal]
    order: list[str]

    def find(self, code: str) -> PendingSnapshotProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingSnapshotProposal) -> None:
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

    def list(self) -> list[PendingSnapshotProposal]:
        out: list[PendingSnapshotProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_snapshot_proposal_store() -> PendingSnapshotProposalStore:
    return MemoryPendingSnapshotProposalStore(items={}, order=[])


@dataclass
class CachedPendingSnapshotProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingSnapshotProposalStore
    entries: dict[str, PendingSnapshotProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingSnapshotProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingSnapshotProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingSnapshotProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingSnapshotProposal]:
        return self.inner.list()


def new_cached_pending_snapshot_proposal_store(
    inner: MemoryPendingSnapshotProposalStore,
    ttl: int,
    clock: Clock,
) -> PendingSnapshotProposalStore:
    return CachedPendingSnapshotProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingSnapshotProposalQuery:
    """Selects pending snapshot proposals. Empty fields match all."""

    title: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingSnapshotProposal) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingSnapshotProposal]) -> list[PendingSnapshotProposal]:
        matched: list[PendingSnapshotProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_snapshot_proposals(
    store: PendingSnapshotProposalStore,
    query: PendingSnapshotProposalQuery,
) -> list[PendingSnapshotProposal]:
    return query.apply(store.list())


class PendingSnapshotProposalFactor(Protocol):
    """One step of the pending snapshot proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingSnapshotProposal, value: float) -> float: ...


@dataclass
class PendingSnapshotProposalRowCountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus row count times {self.weight}"

    def adjust(self, item: PendingSnapshotProposal, value: float) -> float:
        return value + float(item.row_count) * self.weight


@dataclass
class CapPendingSnapshotProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingSnapshotProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TitlePendingSnapshotProposalAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: PendingSnapshotProposal, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumPendingSnapshotProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingSnapshotProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentPendingSnapshotProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingSnapshotProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PendingSnapshotProposalEngine:
    """Runs the pending snapshot proposal steps in order and keeps a trace of each."""

    steps: list[PendingSnapshotProposalFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PendingSnapshotProposal) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[PendingSnapshotProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_pending_snapshot_proposal_engine() -> PendingSnapshotProposalEngine:
    return PendingSnapshotProposalEngine(
        steps=[PendingSnapshotProposalRowCountOffsetAdjuster(weight=0.16), CapPendingSnapshotProposalAdjuster(cap=6909.0), TitlePendingSnapshotProposalAdjuster(factors={"north": 1.11, "central": 1.19}), MinimumPendingSnapshotProposalAdjuster(minimum=33.4), PercentPendingSnapshotProposalAdjuster(percent=16.7)],
        trace=[],
        floor=4.9,
        ceiling=57005.2,
    )


def merge_pending_snapshot_proposal_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_pending_snapshot_proposal() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-snapshot-proposal")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def pending_snapshot_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 77336.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 77336.0:
            break
        spent += amount
        accepted += 1
    return accepted


def pending_snapshot_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def summarize_scheduled_snapshot_preferences_for_proposal(
    items: list[ScheduledSnapshotPreference],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_pending_snapshot_proposals_from_preference(
    items: list[ScheduledSnapshotPreference],
) -> list[PendingSnapshotProposal]:
    out: list[PendingSnapshotProposal] = []
    for item in items:
        derived = new_pending_snapshot_proposal(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def plan_pending_snapshot_proposal(item: PendingSnapshotProposal) -> str:
    return classify_batched_snapshot_agreement(item.net_volume())
