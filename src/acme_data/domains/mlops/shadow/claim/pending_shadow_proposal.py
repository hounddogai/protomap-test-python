"""Pending shadow proposals: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class PendingShadowProposalStatus(StrEnum):
    """Where a pending shadow proposal is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PendingShadowProposal:
    """One pending shadow proposal, with what the planners need to act on it."""

    code: str
    title: str
    duration_minutes: int
    created_at: int
    grace_days: int
    margin: float
    status: PendingShadowProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingShadowProposalStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PendingShadowProposalStatus) -> bool:
        match self.status:
            case PendingShadowProposalStatus.IDLE:
                return next_ == PendingShadowProposalStatus.WARMING or next_ == PendingShadowProposalStatus.READY
            case PendingShadowProposalStatus.WARMING:
                return next_ == PendingShadowProposalStatus.DRAINING
            case PendingShadowProposalStatus.READY:
                return next_ == PendingShadowProposalStatus.DRAINING or next_ == PendingShadowProposalStatus.STOPPED
            case PendingShadowProposalStatus.DRAINING:
                match next_:
                    case PendingShadowProposalStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingShadowProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending shadow proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def net_total(self) -> float:
        return round(float(self.grace_days) - float(self.created_at), 2)

    def copy(self) -> PendingShadowProposal:
        return PendingShadowProposal(
            code=self.code,
            title=self.title,
            duration_minutes=self.duration_minutes,
            created_at=self.created_at,
            grace_days=self.grace_days,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_pending_shadow_proposal(code: str, title: str) -> PendingShadowProposal:
    """Starts a pending shadow proposal in status idle."""
    return PendingShadowProposal(
        code=code,
        title=title,
        duration_minutes=0,
        created_at=0,
        grace_days=0,
        margin=0.0,
        status=PendingShadowProposalStatus.IDLE,
    )


class PendingShadowProposalRule(Protocol):
    """A rule a pending shadow proposal must pass. Check returns its problems, or none."""

    def check(self, item: PendingShadowProposal) -> list[str]: ...


@dataclass
class PendingShadowProposalCodePrefixRule:
    prefix: str

    def check(self, item: PendingShadowProposal) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingShadowProposalGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: PendingShadowProposal) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class PendingShadowProposalCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: PendingShadowProposal) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingShadowProposalCodeLengthRule:
    max_length: int

    def check(self, item: PendingShadowProposal) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingShadowProposalValidator:
    """Runs every rule of a pending shadow proposal."""

    rules: list[PendingShadowProposalRule]

    def validate(self, item: PendingShadowProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingShadowProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingShadowProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_shadow_proposal_validator() -> PendingShadowProposalValidator:
    return PendingShadowProposalValidator(
        rules=[PendingShadowProposalCodePrefixRule(prefix="Q"), PendingShadowProposalGraceDaysRangeRule(min=80, max=255), PendingShadowProposalCreatedAtRangeRule(min=32, max=120), PendingShadowProposalCodeLengthRule(max_length=1000)],
    )


class PendingShadowProposalStore(Protocol):
    """Keeps pending shadow proposals by code."""

    def find(self, code: str) -> PendingShadowProposal | None: ...

    def save(self, item: PendingShadowProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingShadowProposal]: ...


@dataclass
class MemoryPendingShadowProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingShadowProposal]
    order: list[str]

    def find(self, code: str) -> PendingShadowProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingShadowProposal) -> None:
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

    def list(self) -> list[PendingShadowProposal]:
        out: list[PendingShadowProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_shadow_proposal_store() -> PendingShadowProposalStore:
    return MemoryPendingShadowProposalStore(items={}, order=[])


@dataclass
class CachedPendingShadowProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingShadowProposalStore
    entries: dict[str, PendingShadowProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingShadowProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingShadowProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingShadowProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingShadowProposal]:
        return self.inner.list()


def new_cached_pending_shadow_proposal_store(
    inner: MemoryPendingShadowProposalStore,
    ttl: int,
    clock: Clock,
) -> PendingShadowProposalStore:
    return CachedPendingShadowProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingShadowProposalQuery:
    """Selects pending shadow proposals. Empty fields match all."""

    title: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingShadowProposal) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingShadowProposal]) -> list[PendingShadowProposal]:
        matched: list[PendingShadowProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_shadow_proposals(
    store: PendingShadowProposalStore,
    query: PendingShadowProposalQuery,
) -> list[PendingShadowProposal]:
    return query.apply(store.list())


class PendingShadowProposalStep(Protocol):
    """One step of the pending shadow proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingShadowProposal, value: float) -> float: ...


@dataclass
class TitlePendingShadowProposalAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: PendingShadowProposal, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PendingShadowProposalCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: PendingShadowProposal, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class PercentPendingShadowProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingShadowProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapPendingShadowProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingShadowProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumPendingShadowProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingShadowProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredPendingShadowProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingShadowProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PendingShadowProposalEngine:
    """Runs the pending shadow proposal steps in order and keeps a trace of each."""

    steps: list[PendingShadowProposalStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PendingShadowProposal) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingShadowProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_pending_shadow_proposal_engine() -> PendingShadowProposalEngine:
    return PendingShadowProposalEngine(
        steps=[TitlePendingShadowProposalAdjuster(factors={"east": 0.93}), PendingShadowProposalCreatedAtOffsetAdjuster(weight=0.6), PercentPendingShadowProposalAdjuster(percent=14.6), CapPendingShadowProposalAdjuster(cap=24461.0), MinimumPendingShadowProposalAdjuster(minimum=26.5), TieredPendingShadowProposalAdjuster(bounds=[1616.0, 5020.0, 7582.0], rates=[1.18, 0.9, 1.15])],
        trace=[],
        floor=2.0,
        ceiling=79363.8,
    )


@dataclass
class PendingShadowProposalView:
    """How screens and exports show a pending shadow proposal."""

    code: str
    title: str
    duration_minutes_text: str
    created_at_text: str
    grace_days: str
    margin_text: str
    status_label: str


def to_pending_shadow_proposal_view(item: PendingShadowProposal) -> PendingShadowProposalView:
    return PendingShadowProposalView(
        code=item.code,
        title=item.title,
        duration_minutes_text=str(item.duration_minutes),
        created_at_text=str(item.created_at),
        grace_days=str(item.grace_days),
        margin_text=format(item.margin, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_pending_shadow_proposal_views(items: list[PendingShadowProposal]) -> list[PendingShadowProposalView]:
    views: list[PendingShadowProposalView] = []
    for item in items:
        views.append(to_pending_shadow_proposal_view(item))
    return views


def sum_pending_shadow_proposal_view(view: PendingShadowProposalView) -> float:
    parsed_duration_minutes = int(view.duration_minutes_text)
    parsed_created_at = int(view.created_at_text)
    parsed_grace_days = int(view.grace_days)
    return float(parsed_duration_minutes) + float(parsed_created_at) + float(parsed_grace_days)


@dataclass
class PendingShadowProposalService:
    """Moves pending shadow proposals through their life cycle and keeps a journal of what it did."""

    store: PendingShadowProposalStore
    validator: PendingShadowProposalValidator
    clock: Clock
    journal: list[str]
    engine: PendingShadowProposalEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending shadow proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingShadowProposalStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending shadow proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingShadowProposalStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending shadow proposal {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_pending_shadow_proposal_service(
    store: PendingShadowProposalStore,
    clock: Clock,
) -> PendingShadowProposalService:
    return PendingShadowProposalService(
        store=store,
        validator=default_pending_shadow_proposal_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_shadow_proposal_engine(),
    )


def pending_shadow_proposal_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def pending_shadow_proposal_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400
