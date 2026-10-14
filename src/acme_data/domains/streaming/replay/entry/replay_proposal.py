"""Replay proposals: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class ReplayProposalStatus(StrEnum):
    """Where a replay proposal is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ReplayProposal:
    """One replay proposal, with what the planners need to act on it."""

    code: str
    label: str
    reviewer: str
    timezone: str
    currency: str
    job_id: str
    region: str
    weight: float
    status: ReplayProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ReplayProposalStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ReplayProposalStatus) -> bool:
        match self.status:
            case ReplayProposalStatus.PROPOSED:
                return next_ == ReplayProposalStatus.WITHDRAWN
            case ReplayProposalStatus.APPROVED:
                return next_ == ReplayProposalStatus.WITHDRAWN
            case ReplayProposalStatus.REJECTED:
                match next_:
                    case ReplayProposalStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ReplayProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"replay proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'replay proposal'} {self.code}"

    def measured_value(self) -> float:
        return self.weight

    def copy(self) -> ReplayProposal:
        return ReplayProposal(
            code=self.code,
            label=self.label,
            reviewer=self.reviewer,
            timezone=self.timezone,
            currency=self.currency,
            job_id=self.job_id,
            region=self.region,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_replay_proposal(code: str, label: str) -> ReplayProposal:
    """Starts a replay proposal in status proposed."""
    return ReplayProposal(
        code=code,
        label=label,
        reviewer="",
        timezone="",
        currency="",
        job_id="",
        region="",
        weight=0.0,
        status=ReplayProposalStatus.PROPOSED,
    )


class ReplayProposalRule(Protocol):
    """A rule a replay proposal must pass. Check returns its problems, or none."""

    def check(self, item: ReplayProposal) -> list[str]: ...


@dataclass
class ReplayProposalRequiredReviewerRule:
    message: str

    def check(self, item: ReplayProposal) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplayProposalTimezoneLengthRule:
    max_length: int

    def check(self, item: ReplayProposal) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ReplayProposalCodeLengthRule:
    max_length: int

    def check(self, item: ReplayProposal) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ReplayProposalLabelLengthRule:
    max_length: int

    def check(self, item: ReplayProposal) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ReplayProposalValidator:
    """Runs every rule of a replay proposal."""

    rules: list[ReplayProposalRule]

    def validate(self, item: ReplayProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ReplayProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ReplayProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_replay_proposal_validator() -> ReplayProposalValidator:
    return ReplayProposalValidator(
        rules=[ReplayProposalRequiredReviewerRule(message="replay proposal needs this field"), ReplayProposalTimezoneLengthRule(max_length=32), ReplayProposalCodeLengthRule(max_length=3600), ReplayProposalLabelLengthRule(max_length=64)],
    )


class ReplayProposalStore(Protocol):
    """Keeps replay proposals by code."""

    def find(self, code: str) -> ReplayProposal | None: ...

    def save(self, item: ReplayProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ReplayProposal]: ...


@dataclass
class MemoryReplayProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ReplayProposal]
    order: list[str]

    def find(self, code: str) -> ReplayProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ReplayProposal) -> None:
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

    def list(self) -> list[ReplayProposal]:
        out: list[ReplayProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_replay_proposal_store() -> ReplayProposalStore:
    return MemoryReplayProposalStore(items={}, order=[])


@dataclass
class CachedReplayProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryReplayProposalStore
    entries: dict[str, ReplayProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ReplayProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ReplayProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ReplayProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ReplayProposal]:
        return self.inner.list()


def new_cached_replay_proposal_store(
    inner: MemoryReplayProposalStore,
    ttl: int,
    clock: Clock,
) -> ReplayProposalStore:
    return CachedReplayProposalStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ReplayProposalQuery:
    """Selects replay proposals. Empty fields match all."""

    region: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: ReplayProposal) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ReplayProposal]) -> list[ReplayProposal]:
        matched: list[ReplayProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_replay_proposals(store: ReplayProposalStore, query: ReplayProposalQuery) -> list[ReplayProposal]:
    return query.apply(store.list())


class ReplayProposalAdjuster(Protocol):
    """One step of the replay proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ReplayProposal, value: float) -> float: ...


@dataclass
class FlaggedReplayProposalAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ReplayProposal, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapReplayProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ReplayProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingReplayProposalAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ReplayProposal, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ReplayProposalEngine:
    """Runs the replay proposal steps in order and keeps a trace of each."""

    steps: list[ReplayProposalAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ReplayProposal) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ReplayProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_replay_proposal_engine(flags: Registry) -> ReplayProposalEngine:
    return ReplayProposalEngine(
        steps=[FlaggedReplayProposalAdjuster(flags=flags, flag="replay-proposal-manual", percent=4.5), CapReplayProposalAdjuster(cap=10220.0), RoundingReplayProposalAdjuster(step=0.25)],
        trace=[],
        floor=1.2,
        ceiling=35380.3,
    )


def replay_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def classify_replay_proposal(score: float) -> str:
    """Names the band a replay proposal score falls in."""
    if score < 5.3:
        return "elevated"
    if score < 16.6:
        return "critical"
    if score < 59.1:
        return "minimal"
    if score < 94.1:
        return "ok"
    return "high"


def replay_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 71190.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 71190.0:
            break
        spent += amount
        accepted += 1
    return accepted
