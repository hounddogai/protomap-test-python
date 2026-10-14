"""Analysis milestones: the record, its validation rules, stores, views, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.guardrail.guardrail_reservation.guardrail_policy import GuardrailPolicy
from acme_data.domains.experimentation.guardrail.guardrail_reservation.regional_guardrail_reservation import (
    regional_guardrail_reservation_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class AnalysisMilestoneStatus(StrEnum):
    """Where a analysis milestone is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class AnalysisMilestone:
    """One analysis milestone, with what the planners need to act on it."""

    code: str
    label: str
    owner_id: str
    maximum: float
    dataset_id: str
    cost: float
    reviewer: str
    name: str
    limit: int
    locale: str
    status: AnalysisMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AnalysisMilestoneStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: AnalysisMilestoneStatus) -> bool:
        match self.status:
            case AnalysisMilestoneStatus.IDLE:
                match next_:
                    case AnalysisMilestoneStatus.STOPPED:
                        return True
                return False
            case AnalysisMilestoneStatus.WARMING:
                match next_:
                    case AnalysisMilestoneStatus.DRAINING:
                        return True
                return False
            case AnalysisMilestoneStatus.READY:
                return next_ == AnalysisMilestoneStatus.DRAINING
            case AnalysisMilestoneStatus.DRAINING:
                return next_ == AnalysisMilestoneStatus.STOPPED
        return False

    def move_to(self, next_: AnalysisMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"analysis milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_exposure(self) -> float:
        return round(self.maximum * self.cost, 2)

    def copy(self) -> AnalysisMilestone:
        return AnalysisMilestone(
            code=self.code,
            label=self.label,
            owner_id=self.owner_id,
            maximum=self.maximum,
            dataset_id=self.dataset_id,
            cost=self.cost,
            reviewer=self.reviewer,
            name=self.name,
            limit=self.limit,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_analysis_milestone(code: str, label: str) -> AnalysisMilestone:
    """Starts a analysis milestone in status idle."""
    return AnalysisMilestone(
        code=code,
        label=label,
        owner_id="",
        maximum=0.0,
        dataset_id="",
        cost=0.0,
        reviewer="",
        name="",
        limit=0,
        locale="",
        status=AnalysisMilestoneStatus.IDLE,
    )


class AnalysisMilestoneRule(Protocol):
    """A rule a analysis milestone must pass. Check returns its problems, or none."""

    def check(self, item: AnalysisMilestone) -> list[str]: ...


@dataclass
class AnalysisMilestoneCostRangeRule:
    min: float
    max: float

    def check(self, item: AnalysisMilestone) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AnalysisMilestoneRequiredCodeRule:
    message: str

    def check(self, item: AnalysisMilestone) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AnalysisMilestoneRequiredOwnerIdRule:
    message: str

    def check(self, item: AnalysisMilestone) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class AnalysisMilestoneValidator:
    """Runs every rule of a analysis milestone."""

    rules: list[AnalysisMilestoneRule]

    def validate(self, item: AnalysisMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AnalysisMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AnalysisMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_analysis_milestone_validator() -> AnalysisMilestoneValidator:
    return AnalysisMilestoneValidator(
        rules=[AnalysisMilestoneCostRangeRule(min=4.8, max=3461.3), AnalysisMilestoneRequiredCodeRule(message="analysis milestone needs an entry"), AnalysisMilestoneRequiredOwnerIdRule(message="analysis milestone needs an entry")],
    )


class AnalysisMilestoneStore(Protocol):
    """Keeps analysis milestones by code."""

    def find(self, code: str) -> AnalysisMilestone | None: ...

    def save(self, item: AnalysisMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AnalysisMilestone]: ...


@dataclass
class MemoryAnalysisMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AnalysisMilestone]
    order: list[str]

    def find(self, code: str) -> AnalysisMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AnalysisMilestone) -> None:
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

    def list(self) -> list[AnalysisMilestone]:
        out: list[AnalysisMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_analysis_milestone_store() -> AnalysisMilestoneStore:
    return MemoryAnalysisMilestoneStore(items={}, order=[])


@dataclass
class CachedAnalysisMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAnalysisMilestoneStore
    entries: dict[str, AnalysisMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AnalysisMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AnalysisMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AnalysisMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AnalysisMilestone]:
        return self.inner.list()


def new_cached_analysis_milestone_store(
    inner: MemoryAnalysisMilestoneStore,
    ttl: int,
    clock: Clock,
) -> AnalysisMilestoneStore:
    return CachedAnalysisMilestoneStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AnalysisMilestoneQuery:
    """Selects analysis milestones. Empty fields match all."""

    locale: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: AnalysisMilestone) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AnalysisMilestone]) -> list[AnalysisMilestone]:
        matched: list[AnalysisMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_analysis_milestones(
    store: AnalysisMilestoneStore,
    query: AnalysisMilestoneQuery,
) -> list[AnalysisMilestone]:
    return query.apply(store.list())


@dataclass
class AnalysisMilestoneView:
    """How screens and exports show a analysis milestone."""

    code_text: str
    label: str
    owner_id_text: str
    maximum: str
    dataset_id: str
    cost_text: str
    reviewer: str
    name: str
    limit: str
    locale_text: str
    status_label: str


def to_analysis_milestone_view(item: AnalysisMilestone) -> AnalysisMilestoneView:
    return AnalysisMilestoneView(
        code_text=truncate(item.code, 64),
        label=item.label,
        owner_id_text=item.owner_id,
        maximum=format(item.maximum, ".2f"),
        dataset_id=item.dataset_id,
        cost_text=format(item.cost, ".2f"),
        reviewer=item.reviewer,
        name=item.name,
        limit=str(item.limit),
        locale_text=item.locale,
        status_label=f"{item.status}".upper(),
    )


def to_analysis_milestone_views(items: list[AnalysisMilestone]) -> list[AnalysisMilestoneView]:
    views: list[AnalysisMilestoneView] = []
    for item in items:
        views.append(to_analysis_milestone_view(item))
    return views


def sum_analysis_milestone_view(view: AnalysisMilestoneView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_cost = float(view.cost_text)
    parsed_limit = int(view.limit)
    return parsed_maximum + parsed_cost + float(parsed_limit)


@dataclass
class AnalysisMilestoneDesk:
    """Moves analysis milestones through their life cycle and keeps a journal of what it did."""

    store: AnalysisMilestoneStore
    validator: AnalysisMilestoneValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(AnalysisMilestoneStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AnalysisMilestoneStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_analysis_milestone_desk(store: AnalysisMilestoneStore, clock: Clock) -> AnalysisMilestoneDesk:
    return AnalysisMilestoneDesk(
        store=store,
        validator=default_analysis_milestone_validator(),
        clock=clock,
        journal=[],
    )


def probe_analysis_milestone() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("analysis-milestone")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def analysis_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 42790.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 42790.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_guardrail_policies_for_milestone(items: list[GuardrailPolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_analysis_milestones_from_policy(items: list[GuardrailPolicy]) -> list[AnalysisMilestone]:
    out: list[AnalysisMilestone] = []
    for item in items:
        derived = new_analysis_milestone(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def allocate_analysis_milestone(item: AnalysisMilestone) -> str:
    return regional_guardrail_reservation_bucket(item.weighted_exposure())
