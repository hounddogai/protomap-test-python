"""Shadow proposals: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ShadowProposalStatus(StrEnum):
    """Where a shadow proposal is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ShadowProposal:
    """The record of a shadow proposal and its current status."""

    code: str
    label: str
    capacity: int
    sample_rate: float
    starts_at: int
    maximum: float
    status: ShadowProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ShadowProposalStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ShadowProposalStatus) -> bool:
        match self.status:
            case ShadowProposalStatus.IDLE:
                match next_:
                    case ShadowProposalStatus.WARMING:
                        return True
                return False
            case ShadowProposalStatus.WARMING:
                return next_ == ShadowProposalStatus.READY or next_ == ShadowProposalStatus.DRAINING
            case ShadowProposalStatus.READY:
                return next_ == ShadowProposalStatus.STOPPED
            case ShadowProposalStatus.DRAINING:
                return next_ == ShadowProposalStatus.STOPPED
        return False

    def move_to(self, next_: ShadowProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"shadow proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_total(self) -> float:
        return round(self.sample_rate * float(self.capacity), 2)

    def copy(self) -> ShadowProposal:
        return ShadowProposal(
            code=self.code,
            label=self.label,
            capacity=self.capacity,
            sample_rate=self.sample_rate,
            starts_at=self.starts_at,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_shadow_proposal(code: str, label: str) -> ShadowProposal:
    """Starts a shadow proposal in status idle."""
    return ShadowProposal(
        code=code,
        label=label,
        capacity=0,
        sample_rate=0.0,
        starts_at=0,
        maximum=0.0,
        status=ShadowProposalStatus.IDLE,
    )


class ShadowProposalRule(Protocol):
    """A rule a shadow proposal must pass. Check returns its problems, or none."""

    def check(self, item: ShadowProposal) -> list[str]: ...


@dataclass
class ShadowProposalAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ShadowProposal) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is out of range"]
        return []


@dataclass
class ShadowProposalSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: ShadowProposal) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class ShadowProposalStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: ShadowProposal) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ShadowProposalMaximumRangeRule:
    min: float
    max: float

    def check(self, item: ShadowProposal) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ShadowProposalRequiredCodeRule:
    message: str

    def check(self, item: ShadowProposal) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ShadowProposalValidator:
    """Runs every rule of a shadow proposal."""

    rules: list[ShadowProposalRule]

    def validate(self, item: ShadowProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ShadowProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ShadowProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_shadow_proposal_validator() -> ShadowProposalValidator:
    return ShadowProposalValidator(
        rules=[ShadowProposalAllowedCodeRule(allowed=["pending", "default", "capped"]), ShadowProposalSampleRateRangeRule(min=0.1, max=1354.7), ShadowProposalStartsAtRangeRule(min=64, max=86400), ShadowProposalMaximumRangeRule(min=6.9, max=420.3), ShadowProposalRequiredCodeRule(message="shadow proposal needs a value")],
    )


class ShadowProposalStore(Protocol):
    """Keeps shadow proposals by code."""

    def find(self, code: str) -> ShadowProposal | None: ...

    def save(self, item: ShadowProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ShadowProposal]: ...


@dataclass
class MemoryShadowProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ShadowProposal]
    order: list[str]

    def find(self, code: str) -> ShadowProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ShadowProposal) -> None:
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

    def list(self) -> list[ShadowProposal]:
        out: list[ShadowProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_shadow_proposal_store() -> ShadowProposalStore:
    return MemoryShadowProposalStore(items={}, order=[])


@dataclass
class CachedShadowProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryShadowProposalStore
    entries: dict[str, ShadowProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ShadowProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ShadowProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ShadowProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ShadowProposal]:
        return self.inner.list()


def new_cached_shadow_proposal_store(
    inner: MemoryShadowProposalStore,
    ttl: int,
    clock: Clock,
) -> ShadowProposalStore:
    return CachedShadowProposalStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ShadowProposalQuery:
    """Selects shadow proposals. Empty fields match all."""

    label: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: ShadowProposal) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ShadowProposal]) -> list[ShadowProposal]:
        matched: list[ShadowProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_shadow_proposals(store: ShadowProposalStore, query: ShadowProposalQuery) -> list[ShadowProposal]:
    return query.apply(store.list())


class ShadowProposalStep(Protocol):
    """One step of the shadow proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ShadowProposal, value: float) -> float: ...


@dataclass
class TieredShadowProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ShadowProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapShadowProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ShadowProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumShadowProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ShadowProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ShadowProposalCapacityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus capacity times {self.weight}"

    def adjust(self, item: ShadowProposal, value: float) -> float:
        return value + float(item.capacity) * self.weight


@dataclass
class LabelShadowProposalAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ShadowProposal, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentShadowProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ShadowProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ShadowProposalEngine:
    """Runs the shadow proposal steps in order and keeps a trace of each."""

    steps: list[ShadowProposalStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ShadowProposal) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[ShadowProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_shadow_proposal_engine() -> ShadowProposalEngine:
    return ShadowProposalEngine(
        steps=[TieredShadowProposalAdjuster(bounds=[2782.0, 5086.0, 5391.0], rates=[0.87, 1.01, 0.99]), CapShadowProposalAdjuster(cap=16067.0), MinimumShadowProposalAdjuster(minimum=40.3), ShadowProposalCapacityOffsetAdjuster(weight=1.12), LabelShadowProposalAdjuster(factors={"central": 1.11}), PercentShadowProposalAdjuster(percent=-24.9)],
        trace=[],
        floor=1.4,
        ceiling=6578.4,
    )


@dataclass
class ShadowProposalReport:
    """Totals of shadow proposals by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_shadow_proposal_report(title: str, items: list[ShadowProposal], clock: Clock) -> ShadowProposalReport:
    groups: dict[str, list[ShadowProposal]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ShadowProposal] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_total()), 2)
        counts[key] = len(members)
    return ShadowProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ShadowProposalWorkflow:
    """Moves shadow proposals through their life cycle and keeps a journal of what it did."""

    store: ShadowProposalStore
    validator: ShadowProposalValidator
    clock: Clock
    journal: list[str]
    engine: ShadowProposalEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(ShadowProposalStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ShadowProposalStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow proposal {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_shadow_proposal_workflow(store: ShadowProposalStore, clock: Clock) -> ShadowProposalWorkflow:
    return ShadowProposalWorkflow(
        store=store,
        validator=default_shadow_proposal_validator(),
        clock=clock,
        journal=[],
        engine=default_shadow_proposal_engine(),
    )


def shadow_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 25346.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 25346.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_shadow_proposal(score: float) -> str:
    """Names the band a shadow proposal score falls in."""
    if score < 3.5:
        return "watch"
    if score < 5.9:
        return "medium"
    if score < 90.0:
        return "high"
    return "minimal"


def shadow_proposal_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.37
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def shadow_proposal_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
