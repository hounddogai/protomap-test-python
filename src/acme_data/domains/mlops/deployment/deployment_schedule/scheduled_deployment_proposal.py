"""Scheduled deployment proposals: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ScheduledDeploymentProposalStatus(StrEnum):
    """Where a scheduled deployment proposal is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ScheduledDeploymentProposal:
    """One scheduled deployment proposal, with what the planners need to act on it."""

    code: str
    name: str
    discount: float
    pinned: bool
    duration_minutes: int
    amount: float
    approved: bool
    ceiling: float
    status: ScheduledDeploymentProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledDeploymentProposalStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ScheduledDeploymentProposalStatus) -> bool:
        match self.status:
            case ScheduledDeploymentProposalStatus.NEW:
                match next_:
                    case ScheduledDeploymentProposalStatus.QUEUED | ScheduledDeploymentProposalStatus.DONE:
                        return True
                return False
            case ScheduledDeploymentProposalStatus.QUEUED:
                match next_:
                    case ScheduledDeploymentProposalStatus.DONE | ScheduledDeploymentProposalStatus.FAILED:
                        return True
                return False
            case ScheduledDeploymentProposalStatus.RUNNING:
                return next_ == ScheduledDeploymentProposalStatus.DONE or next_ == ScheduledDeploymentProposalStatus.FAILED
            case ScheduledDeploymentProposalStatus.DONE:
                match next_:
                    case ScheduledDeploymentProposalStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledDeploymentProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled deployment proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def net_total(self) -> float:
        return round(float(self.duration_minutes) - self.ceiling, 2)

    def copy(self) -> ScheduledDeploymentProposal:
        return ScheduledDeploymentProposal(
            code=self.code,
            name=self.name,
            discount=self.discount,
            pinned=self.pinned,
            duration_minutes=self.duration_minutes,
            amount=self.amount,
            approved=self.approved,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_scheduled_deployment_proposal(code: str, name: str) -> ScheduledDeploymentProposal:
    """Starts a scheduled deployment proposal in status new."""
    return ScheduledDeploymentProposal(
        code=code,
        name=name,
        discount=0.0,
        pinned=False,
        duration_minutes=0,
        amount=0.0,
        approved=False,
        ceiling=0.0,
        status=ScheduledDeploymentProposalStatus.NEW,
    )


class ScheduledDeploymentProposalRule(Protocol):
    """A rule a scheduled deployment proposal must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledDeploymentProposal) -> list[str]: ...


@dataclass
class ScheduledDeploymentProposalDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledDeploymentProposal) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class ScheduledDeploymentProposalDiscountRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledDeploymentProposal) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class ScheduledDeploymentProposalCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledDeploymentProposal) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledDeploymentProposalRequiredNameRule:
    message: str

    def check(self, item: ScheduledDeploymentProposal) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledDeploymentProposalCeilingRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledDeploymentProposal) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledDeploymentProposalValidator:
    """Runs every rule of a scheduled deployment proposal."""

    rules: list[ScheduledDeploymentProposalRule]

    def validate(self, item: ScheduledDeploymentProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledDeploymentProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledDeploymentProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_deployment_proposal_validator() -> ScheduledDeploymentProposalValidator:
    return ScheduledDeploymentProposalValidator(
        rules=[ScheduledDeploymentProposalDurationMinutesRangeRule(min=3600, max=86400), ScheduledDeploymentProposalDiscountRangeRule(min=0.7, max=2005.2), ScheduledDeploymentProposalCodeLengthRule(max_length=120), ScheduledDeploymentProposalRequiredNameRule(message="scheduled deployment proposal needs an entry"), ScheduledDeploymentProposalCeilingRangeRule(min=6.5, max=4131.5)],
    )


class ScheduledDeploymentProposalStore(Protocol):
    """Keeps scheduled deployment proposals by code."""

    def find(self, code: str) -> ScheduledDeploymentProposal | None: ...

    def save(self, item: ScheduledDeploymentProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledDeploymentProposal]: ...


@dataclass
class MemoryScheduledDeploymentProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledDeploymentProposal]
    order: list[str]

    def find(self, code: str) -> ScheduledDeploymentProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledDeploymentProposal) -> None:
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

    def list(self) -> list[ScheduledDeploymentProposal]:
        out: list[ScheduledDeploymentProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_deployment_proposal_store() -> ScheduledDeploymentProposalStore:
    return MemoryScheduledDeploymentProposalStore(items={}, order=[])


@dataclass
class CachedScheduledDeploymentProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledDeploymentProposalStore
    entries: dict[str, ScheduledDeploymentProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledDeploymentProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledDeploymentProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledDeploymentProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledDeploymentProposal]:
        return self.inner.list()


def new_cached_scheduled_deployment_proposal_store(
    inner: MemoryScheduledDeploymentProposalStore,
    ttl: int,
    clock: Clock,
) -> ScheduledDeploymentProposalStore:
    return CachedScheduledDeploymentProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledDeploymentProposalQuery:
    """Selects scheduled deployment proposals. Empty fields match all."""

    name: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledDeploymentProposal) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledDeploymentProposal]) -> list[ScheduledDeploymentProposal]:
        matched: list[ScheduledDeploymentProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_deployment_proposals(
    store: ScheduledDeploymentProposalStore,
    query: ScheduledDeploymentProposalQuery,
) -> list[ScheduledDeploymentProposal]:
    return query.apply(store.list())


class ScheduledDeploymentProposalFactor(Protocol):
    """One step of the scheduled deployment proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledDeploymentProposal, value: float) -> float: ...


@dataclass
class NameScheduledDeploymentProposalAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ScheduledDeploymentProposal, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedScheduledDeploymentProposalAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledDeploymentProposal, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingScheduledDeploymentProposalAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledDeploymentProposal, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapScheduledDeploymentProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledDeploymentProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumScheduledDeploymentProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledDeploymentProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredScheduledDeploymentProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledDeploymentProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ScheduledDeploymentProposalEngine:
    """Runs the scheduled deployment proposal steps in order and keeps a trace of each."""

    steps: list[ScheduledDeploymentProposalFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ScheduledDeploymentProposal) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[ScheduledDeploymentProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_scheduled_deployment_proposal_engine(flags: Registry) -> ScheduledDeploymentProposalEngine:
    return ScheduledDeploymentProposalEngine(
        steps=[NameScheduledDeploymentProposalAdjuster(factors={"central": 1.07}), FlaggedScheduledDeploymentProposalAdjuster(flags=flags, flag="scheduled-deployment-proposal-capped", percent=1.5), RoundingScheduledDeploymentProposalAdjuster(step=0.5), CapScheduledDeploymentProposalAdjuster(cap=30904.0), MinimumScheduledDeploymentProposalAdjuster(minimum=44.8), TieredScheduledDeploymentProposalAdjuster(bounds=[67.0, 1386.0, 9747.0, 9921.0], rates=[1.13, 1.1, 0.93, 0.81])],
        trace=[],
        floor=0.1,
        ceiling=87217.6,
    )


def probe_scheduled_deployment_proposal() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-deployment-proposal")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def scheduled_deployment_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def scheduled_deployment_proposal_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
