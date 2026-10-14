"""Measure proposals: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class MeasureProposalStatus(StrEnum):
    """Where a measure proposal is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class MeasureProposal:
    """One measure proposal, with what the planners need to act on it."""

    code: str
    title: str
    attempts: int
    threshold: float
    source: str
    retries: int
    feature_name: str
    description: str
    active: bool
    status: MeasureProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MeasureProposalStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: MeasureProposalStatus) -> bool:
        match self.status:
            case MeasureProposalStatus.IDLE:
                match next_:
                    case MeasureProposalStatus.READY:
                        return True
                return False
            case MeasureProposalStatus.WARMING:
                match next_:
                    case MeasureProposalStatus.DRAINING | MeasureProposalStatus.STOPPED:
                        return True
                return False
            case MeasureProposalStatus.READY:
                match next_:
                    case MeasureProposalStatus.DRAINING | MeasureProposalStatus.STOPPED:
                        return True
                return False
            case MeasureProposalStatus.DRAINING:
                match next_:
                    case MeasureProposalStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: MeasureProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"measure proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def net_load(self) -> float:
        return round(float(self.retries) - self.threshold, 2)

    def copy(self) -> MeasureProposal:
        return MeasureProposal(
            code=self.code,
            title=self.title,
            attempts=self.attempts,
            threshold=self.threshold,
            source=self.source,
            retries=self.retries,
            feature_name=self.feature_name,
            description=self.description,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_measure_proposal(code: str, title: str) -> MeasureProposal:
    """Starts a measure proposal in status idle."""
    return MeasureProposal(
        code=code,
        title=title,
        attempts=0,
        threshold=0.0,
        source="",
        retries=0,
        feature_name="",
        description="",
        active=False,
        status=MeasureProposalStatus.IDLE,
    )


class MeasureProposalRule(Protocol):
    """A rule a measure proposal must pass. Check returns its problems, or none."""

    def check(self, item: MeasureProposal) -> list[str]: ...


@dataclass
class MeasureProposalTitleLengthRule:
    max_length: int

    def check(self, item: MeasureProposal) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MeasureProposalCodeLengthRule:
    max_length: int

    def check(self, item: MeasureProposal) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MeasureProposalThresholdRangeRule:
    min: float
    max: float

    def check(self, item: MeasureProposal) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class MeasureProposalValidator:
    """Runs every rule of a measure proposal."""

    rules: list[MeasureProposalRule]

    def validate(self, item: MeasureProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MeasureProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MeasureProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_measure_proposal_validator() -> MeasureProposalValidator:
    return MeasureProposalValidator(
        rules=[MeasureProposalTitleLengthRule(max_length=86400), MeasureProposalCodeLengthRule(max_length=1000), MeasureProposalThresholdRangeRule(min=6.9, max=3190.8)],
    )


class MeasureProposalStore(Protocol):
    """Keeps measure proposals by code."""

    def find(self, code: str) -> MeasureProposal | None: ...

    def save(self, item: MeasureProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MeasureProposal]: ...


@dataclass
class MemoryMeasureProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MeasureProposal]
    order: list[str]

    def find(self, code: str) -> MeasureProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MeasureProposal) -> None:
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

    def list(self) -> list[MeasureProposal]:
        out: list[MeasureProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_measure_proposal_store() -> MeasureProposalStore:
    return MemoryMeasureProposalStore(items={}, order=[])


@dataclass
class CachedMeasureProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMeasureProposalStore
    entries: dict[str, MeasureProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MeasureProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MeasureProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MeasureProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MeasureProposal]:
        return self.inner.list()


def new_cached_measure_proposal_store(
    inner: MemoryMeasureProposalStore,
    ttl: int,
    clock: Clock,
) -> MeasureProposalStore:
    return CachedMeasureProposalStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MeasureProposalQuery:
    """Selects measure proposals. Empty fields match all."""

    source: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: MeasureProposal) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MeasureProposal]) -> list[MeasureProposal]:
        matched: list[MeasureProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_measure_proposals(store: MeasureProposalStore, query: MeasureProposalQuery) -> list[MeasureProposal]:
    return query.apply(store.list())


class MeasureProposalStep(Protocol):
    """One step of the measure proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MeasureProposal, value: float) -> float: ...


@dataclass
class CapMeasureProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MeasureProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentMeasureProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MeasureProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingMeasureProposalAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MeasureProposal, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumMeasureProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MeasureProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class MeasureProposalAttemptsOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus attempts times {self.weight}"

    def adjust(self, item: MeasureProposal, value: float) -> float:
        return value + float(item.attempts) * self.weight


@dataclass
class MeasureProposalEngine:
    """Runs the measure proposal steps in order and keeps a trace of each."""

    steps: list[MeasureProposalStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: MeasureProposal) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MeasureProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_measure_proposal_engine() -> MeasureProposalEngine:
    return MeasureProposalEngine(
        steps=[CapMeasureProposalAdjuster(cap=36846.0), PercentMeasureProposalAdjuster(percent=4.2), RoundingMeasureProposalAdjuster(step=1.0), MinimumMeasureProposalAdjuster(minimum=2.0), MeasureProposalAttemptsOffsetAdjuster(weight=0.8)],
        trace=[],
        floor=3.7,
        ceiling=9088.9,
    )


def probe_measure_proposal() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("measure-proposal")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def measure_proposal_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def measure_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def merge_measure_proposal_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
