"""Batched experiment proposals: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BatchedExperimentProposalStatus(StrEnum):
    """Where a batched experiment proposal is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class BatchedExperimentProposal:
    """A batched experiment proposal. Its code is unique within a tenant."""

    code: str
    name: str
    grace_days: int
    bytes_scanned: int
    revision: int
    visible: bool
    timezone: str
    owner_id: str
    pinned: bool
    retries: int
    status: BatchedExperimentProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedExperimentProposalStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: BatchedExperimentProposalStatus) -> bool:
        match self.status:
            case BatchedExperimentProposalStatus.NEW:
                match next_:
                    case BatchedExperimentProposalStatus.FAILED:
                        return True
                return False
            case BatchedExperimentProposalStatus.QUEUED:
                return next_ == BatchedExperimentProposalStatus.DONE or next_ == BatchedExperimentProposalStatus.FAILED
            case BatchedExperimentProposalStatus.RUNNING:
                match next_:
                    case BatchedExperimentProposalStatus.DONE | BatchedExperimentProposalStatus.FAILED:
                        return True
                return False
            case BatchedExperimentProposalStatus.DONE:
                return next_ == BatchedExperimentProposalStatus.FAILED
        return False

    def move_to(self, next_: BatchedExperimentProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched experiment proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'batched experiment proposal'} {self.code}"

    def effective_value(self) -> float:
        return round(float(self.retries) - float(self.bytes_scanned), 2)

    def copy(self) -> BatchedExperimentProposal:
        return BatchedExperimentProposal(
            code=self.code,
            name=self.name,
            grace_days=self.grace_days,
            bytes_scanned=self.bytes_scanned,
            revision=self.revision,
            visible=self.visible,
            timezone=self.timezone,
            owner_id=self.owner_id,
            pinned=self.pinned,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_batched_experiment_proposal(code: str, name: str) -> BatchedExperimentProposal:
    """Starts a batched experiment proposal in status new."""
    return BatchedExperimentProposal(
        code=code,
        name=name,
        grace_days=0,
        bytes_scanned=0,
        revision=0,
        visible=False,
        timezone="",
        owner_id="",
        pinned=False,
        retries=0,
        status=BatchedExperimentProposalStatus.NEW,
    )


class BatchedExperimentProposalRule(Protocol):
    """A rule a batched experiment proposal must pass. Check returns its problems, or none."""

    def check(self, item: BatchedExperimentProposal) -> list[str]: ...


@dataclass
class BatchedExperimentProposalRequiredTimezoneRule:
    message: str

    def check(self, item: BatchedExperimentProposal) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedExperimentProposalCodePrefixRule:
    prefix: str

    def check(self, item: BatchedExperimentProposal) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedExperimentProposalVisibleGuardRule:
    limit: int

    def check(self, item: BatchedExperimentProposal) -> list[str]:
        if item.visible and item.grace_days > self.limit:
            return [f"grace days {item.grace_days} exceeds {self.limit} while visible"]
        return []


@dataclass
class BatchedExperimentProposalCodeLengthRule:
    max_length: int

    def check(self, item: BatchedExperimentProposal) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedExperimentProposalRetriesRangeRule:
    min: int
    max: int

    def check(self, item: BatchedExperimentProposal) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class BatchedExperimentProposalValidator:
    """Runs every rule of a batched experiment proposal."""

    rules: list[BatchedExperimentProposalRule]

    def validate(self, item: BatchedExperimentProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedExperimentProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedExperimentProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_experiment_proposal_validator() -> BatchedExperimentProposalValidator:
    return BatchedExperimentProposalValidator(
        rules=[BatchedExperimentProposalRequiredTimezoneRule(message="batched experiment proposal needs this field"), BatchedExperimentProposalCodePrefixRule(prefix="X"), BatchedExperimentProposalVisibleGuardRule(limit=255), BatchedExperimentProposalCodeLengthRule(max_length=120), BatchedExperimentProposalRetriesRangeRule(min=255, max=3600)],
    )


class BatchedExperimentProposalStore(Protocol):
    """Keeps batched experiment proposals by code."""

    def find(self, code: str) -> BatchedExperimentProposal | None: ...

    def save(self, item: BatchedExperimentProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedExperimentProposal]: ...


@dataclass
class MemoryBatchedExperimentProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedExperimentProposal]
    order: list[str]

    def find(self, code: str) -> BatchedExperimentProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedExperimentProposal) -> None:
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

    def list(self) -> list[BatchedExperimentProposal]:
        out: list[BatchedExperimentProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_experiment_proposal_store() -> BatchedExperimentProposalStore:
    return MemoryBatchedExperimentProposalStore(items={}, order=[])


@dataclass
class CachedBatchedExperimentProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedExperimentProposalStore
    entries: dict[str, BatchedExperimentProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedExperimentProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedExperimentProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedExperimentProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedExperimentProposal]:
        return self.inner.list()


def new_cached_batched_experiment_proposal_store(
    inner: MemoryBatchedExperimentProposalStore,
    ttl: int,
    clock: Clock,
) -> BatchedExperimentProposalStore:
    return CachedBatchedExperimentProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedExperimentProposalQuery:
    """Selects batched experiment proposals. Empty fields match all."""

    name: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedExperimentProposal) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedExperimentProposal]) -> list[BatchedExperimentProposal]:
        matched: list[BatchedExperimentProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_experiment_proposals(
    store: BatchedExperimentProposalStore,
    query: BatchedExperimentProposalQuery,
) -> list[BatchedExperimentProposal]:
    return query.apply(store.list())


class BatchedExperimentProposalStep(Protocol):
    """One step of the batched experiment proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedExperimentProposal, value: float) -> float: ...


@dataclass
class FlaggedBatchedExperimentProposalAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedExperimentProposal, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumBatchedExperimentProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedExperimentProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class BatchedExperimentProposalGraceDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus grace days times {self.weight}"

    def adjust(self, item: BatchedExperimentProposal, value: float) -> float:
        return value + float(item.grace_days) * self.weight


@dataclass
class PercentBatchedExperimentProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedExperimentProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BatchedExperimentProposalEngine:
    """Runs the batched experiment proposal steps in order and keeps a trace of each."""

    steps: list[BatchedExperimentProposalStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: BatchedExperimentProposal) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[BatchedExperimentProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_batched_experiment_proposal_engine(flags: Registry) -> BatchedExperimentProposalEngine:
    return BatchedExperimentProposalEngine(
        steps=[FlaggedBatchedExperimentProposalAdjuster(flags=flags, flag="batched-experiment-proposal-rolling", percent=4.3), MinimumBatchedExperimentProposalAdjuster(minimum=20.8), BatchedExperimentProposalGraceDaysOffsetAdjuster(weight=1.38), PercentBatchedExperimentProposalAdjuster(percent=-17.3)],
        trace=[],
        floor=3.7,
        ceiling=61954.6,
    )


@dataclass
class BatchedExperimentProposalView:
    """How screens and exports show a batched experiment proposal."""

    code: str
    name: str
    grace_days: str
    bytes_scanned: str
    revision_text: str
    visible_text: str
    timezone_text: str
    owner_id: str
    pinned: str
    retries: str
    status_label: str


def to_batched_experiment_proposal_view(item: BatchedExperimentProposal) -> BatchedExperimentProposalView:
    return BatchedExperimentProposalView(
        code=item.code,
        name=item.name,
        grace_days=str(item.grace_days),
        bytes_scanned=str(item.bytes_scanned),
        revision_text=str(item.revision),
        visible_text=f"{item.visible}",
        timezone_text=truncate(item.timezone, 64),
        owner_id=item.owner_id,
        pinned=f"{item.pinned}",
        retries=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_batched_experiment_proposal_views(
    items: list[BatchedExperimentProposal],
) -> list[BatchedExperimentProposalView]:
    views: list[BatchedExperimentProposalView] = []
    for item in items:
        views.append(to_batched_experiment_proposal_view(item))
    return views


def sum_batched_experiment_proposal_view(view: BatchedExperimentProposalView) -> float:
    parsed_grace_days = int(view.grace_days)
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_revision = int(view.revision_text)
    return float(parsed_grace_days) + float(parsed_bytes_scanned) + float(parsed_revision)


@dataclass
class BatchedExperimentProposalReport:
    """Totals of batched experiment proposals by name."""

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


def build_batched_experiment_proposal_report(
    title: str,
    items: list[BatchedExperimentProposal],
    clock: Clock,
) -> BatchedExperimentProposalReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return BatchedExperimentProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def batched_experiment_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 53204.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 53204.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_batched_experiment_proposal() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-experiment-proposal")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_batched_experiment_proposal(score: float) -> str:
    """Names the band a batched experiment proposal score falls in."""
    if score < 26.9:
        return "critical"
    if score < 27.6:
        return "low"
    if score < 50.9:
        return "minimal"
    if score < 71.0:
        return "elevated"
    return "medium"


def batched_experiment_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600
