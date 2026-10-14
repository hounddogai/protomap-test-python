"""Weighted steward proposals: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedStewardProposalStatus(StrEnum):
    """Where a weighted steward proposal is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class WeightedStewardProposal:
    """A weighted steward proposal. Its code is unique within a tenant."""

    code: str
    name: str
    owner_team: str
    external_ref: str
    phone: str
    retries: int
    floor_value: float
    schema_version: int
    created_at: int
    status: WeightedStewardProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedStewardProposalStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: WeightedStewardProposalStatus) -> bool:
        match self.status:
            case WeightedStewardProposalStatus.IDLE:
                return next_ == WeightedStewardProposalStatus.READY
            case WeightedStewardProposalStatus.WARMING:
                return next_ == WeightedStewardProposalStatus.READY
            case WeightedStewardProposalStatus.READY:
                return next_ == WeightedStewardProposalStatus.DRAINING or next_ == WeightedStewardProposalStatus.STOPPED
            case WeightedStewardProposalStatus.DRAINING:
                return next_ == WeightedStewardProposalStatus.STOPPED
        return False

    def move_to(self, next_: WeightedStewardProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted steward proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{'weighted steward proposal'} {self.code}"

    def effective_volume(self) -> float:
        return round(float(self.retries) * float(self.schema_version), 2)

    def copy(self) -> WeightedStewardProposal:
        return WeightedStewardProposal(
            code=self.code,
            name=self.name,
            owner_team=self.owner_team,
            external_ref=self.external_ref,
            phone=self.phone,
            retries=self.retries,
            floor_value=self.floor_value,
            schema_version=self.schema_version,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_weighted_steward_proposal(code: str, name: str) -> WeightedStewardProposal:
    """Starts a weighted steward proposal in status idle."""
    return WeightedStewardProposal(
        code=code,
        name=name,
        owner_team="",
        external_ref="",
        phone="",
        retries=0,
        floor_value=0.0,
        schema_version=0,
        created_at=0,
        status=WeightedStewardProposalStatus.IDLE,
    )


class WeightedStewardProposalRule(Protocol):
    """A rule a weighted steward proposal must pass. Check returns its problems, or none."""

    def check(self, item: WeightedStewardProposal) -> list[str]: ...


@dataclass
class WeightedStewardProposalSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: WeightedStewardProposal) -> list[str]:
        value = item.schema_version
        if value < self.min or value > self.max:
            return [f"schema version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedStewardProposalRequiredOwnerTeamRule:
    message: str

    def check(self, item: WeightedStewardProposal) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedStewardProposalRequiredExternalRefRule:
    message: str

    def check(self, item: WeightedStewardProposal) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedStewardProposalRetriesRangeRule:
    min: int
    max: int

    def check(self, item: WeightedStewardProposal) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class WeightedStewardProposalValidator:
    """Runs every rule of a weighted steward proposal."""

    rules: list[WeightedStewardProposalRule]

    def validate(self, item: WeightedStewardProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedStewardProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedStewardProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_steward_proposal_validator() -> WeightedStewardProposalValidator:
    return WeightedStewardProposalValidator(
        rules=[WeightedStewardProposalSchemaVersionRangeRule(min=255, max=86400), WeightedStewardProposalRequiredOwnerTeamRule(message="weighted steward proposal needs this field"), WeightedStewardProposalRequiredExternalRefRule(message="weighted steward proposal needs a value"), WeightedStewardProposalRetriesRangeRule(min=1000, max=1000)],
    )


class WeightedStewardProposalStore(Protocol):
    """Keeps weighted steward proposals by code."""

    def find(self, code: str) -> WeightedStewardProposal | None: ...

    def save(self, item: WeightedStewardProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedStewardProposal]: ...


@dataclass
class MemoryWeightedStewardProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedStewardProposal]
    order: list[str]

    def find(self, code: str) -> WeightedStewardProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedStewardProposal) -> None:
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

    def list(self) -> list[WeightedStewardProposal]:
        out: list[WeightedStewardProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_steward_proposal_store() -> WeightedStewardProposalStore:
    return MemoryWeightedStewardProposalStore(items={}, order=[])


@dataclass
class CachedWeightedStewardProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedStewardProposalStore
    entries: dict[str, WeightedStewardProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedStewardProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedStewardProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedStewardProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedStewardProposal]:
        return self.inner.list()


def new_cached_weighted_steward_proposal_store(
    inner: MemoryWeightedStewardProposalStore,
    ttl: int,
    clock: Clock,
) -> WeightedStewardProposalStore:
    return CachedWeightedStewardProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedStewardProposalQuery:
    """Selects weighted steward proposals. Empty fields match all."""

    owner_team: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedStewardProposal) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedStewardProposal]) -> list[WeightedStewardProposal]:
        matched: list[WeightedStewardProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_steward_proposals(
    store: WeightedStewardProposalStore,
    query: WeightedStewardProposalQuery,
) -> list[WeightedStewardProposal]:
    return query.apply(store.list())


class WeightedStewardProposalModifier(Protocol):
    """One step of the weighted steward proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedStewardProposal, value: float) -> float: ...


@dataclass
class PercentWeightedStewardProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedStewardProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumWeightedStewardProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedStewardProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingWeightedStewardProposalAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedStewardProposal, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class WeightedStewardProposalEngine:
    """Runs the weighted steward proposal steps in order and keeps a trace of each."""

    steps: list[WeightedStewardProposalModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: WeightedStewardProposal) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedStewardProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_weighted_steward_proposal_engine() -> WeightedStewardProposalEngine:
    return WeightedStewardProposalEngine(
        steps=[PercentWeightedStewardProposalAdjuster(percent=-10.3), MinimumWeightedStewardProposalAdjuster(minimum=33.3), RoundingWeightedStewardProposalAdjuster(step=1.0)],
        trace=[],
        floor=1.0,
        ceiling=97712.6,
    )


@dataclass
class WeightedStewardProposalView:
    """How screens and exports show a weighted steward proposal."""

    code: str
    name: str
    owner_team: str
    external_ref: str
    phone: str
    retries: str
    floor_value_text: str
    schema_version: str
    created_at: str
    status_label: str


def to_weighted_steward_proposal_view(item: WeightedStewardProposal) -> WeightedStewardProposalView:
    return WeightedStewardProposalView(
        code=item.code,
        name=item.name,
        owner_team=item.owner_team,
        external_ref=truncate(item.external_ref, 40),
        phone=item.phone,
        retries=str(item.retries),
        floor_value_text=format(item.floor_value, ".2f"),
        schema_version=str(item.schema_version),
        created_at=str(item.created_at),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_steward_proposal_views(items: list[WeightedStewardProposal]) -> list[WeightedStewardProposalView]:
    views: list[WeightedStewardProposalView] = []
    for item in items:
        views.append(to_weighted_steward_proposal_view(item))
    return views


def sum_weighted_steward_proposal_view(view: WeightedStewardProposalView) -> float:
    parsed_retries = int(view.retries)
    parsed_floor_value = float(view.floor_value_text)
    parsed_schema_version = int(view.schema_version)
    return float(parsed_retries) + parsed_floor_value + float(parsed_schema_version)


@dataclass
class WeightedStewardProposalReport:
    """Totals of weighted steward proposals by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_weighted_steward_proposal_report(
    title: str,
    items: list[WeightedStewardProposal],
    clock: Clock,
) -> WeightedStewardProposalReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_volume()
        counts[key] = counts.get(key, 0) + 1
    return WeightedStewardProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def weighted_steward_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 51353.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 51353.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_weighted_steward_proposal(score: float) -> str:
    """Names the band a weighted steward proposal score falls in."""
    if score < 7.1:
        return "medium"
    if score < 25.1:
        return "critical"
    return "watch"
