"""Weighted exposure milestones: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedExposureMilestoneStatus(StrEnum):
    """Where a weighted exposure milestone is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class WeightedExposureMilestone:
    """A weighted exposure milestone. Its code is unique within a tenant."""

    code: str
    label: str
    reviewer: str
    starts_at: int
    external_ref: str
    ceiling: float
    budget: float
    phone: str
    status: WeightedExposureMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedExposureMilestoneStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedExposureMilestoneStatus) -> bool:
        match self.status:
            case WeightedExposureMilestoneStatus.REQUESTED:
                match next_:
                    case WeightedExposureMilestoneStatus.GRANTED:
                        return True
                return False
            case WeightedExposureMilestoneStatus.GRANTED:
                return next_ == WeightedExposureMilestoneStatus.EXPIRED
            case WeightedExposureMilestoneStatus.REVOKED:
                match next_:
                    case WeightedExposureMilestoneStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedExposureMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted exposure milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def effective_volume(self) -> float:
        return round(self.budget * float(self.starts_at), 2)

    def copy(self) -> WeightedExposureMilestone:
        return WeightedExposureMilestone(
            code=self.code,
            label=self.label,
            reviewer=self.reviewer,
            starts_at=self.starts_at,
            external_ref=self.external_ref,
            ceiling=self.ceiling,
            budget=self.budget,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_weighted_exposure_milestone(code: str, label: str) -> WeightedExposureMilestone:
    """Starts a weighted exposure milestone in status requested."""
    return WeightedExposureMilestone(
        code=code,
        label=label,
        reviewer="",
        starts_at=0,
        external_ref="",
        ceiling=0.0,
        budget=0.0,
        phone="",
        status=WeightedExposureMilestoneStatus.REQUESTED,
    )


class WeightedExposureMilestoneRule(Protocol):
    """A rule a weighted exposure milestone must pass. Check returns its problems, or none."""

    def check(self, item: WeightedExposureMilestone) -> list[str]: ...


@dataclass
class WeightedExposureMilestoneExternalRefLengthRule:
    max_length: int

    def check(self, item: WeightedExposureMilestone) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedExposureMilestoneStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: WeightedExposureMilestone) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedExposureMilestoneRequiredCodeRule:
    message: str

    def check(self, item: WeightedExposureMilestone) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedExposureMilestoneRequiredExternalRefRule:
    message: str

    def check(self, item: WeightedExposureMilestone) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedExposureMilestoneReviewerLengthRule:
    max_length: int

    def check(self, item: WeightedExposureMilestone) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedExposureMilestoneRequiredLabelRule:
    message: str

    def check(self, item: WeightedExposureMilestone) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedExposureMilestoneValidator:
    """Runs every rule of a weighted exposure milestone."""

    rules: list[WeightedExposureMilestoneRule]

    def validate(self, item: WeightedExposureMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedExposureMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedExposureMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_exposure_milestone_validator() -> WeightedExposureMilestoneValidator:
    return WeightedExposureMilestoneValidator(
        rules=[WeightedExposureMilestoneExternalRefLengthRule(max_length=64), WeightedExposureMilestoneStartsAtRangeRule(min=32, max=86400), WeightedExposureMilestoneRequiredCodeRule(message="weighted exposure milestone needs a value"), WeightedExposureMilestoneRequiredExternalRefRule(message="weighted exposure milestone needs a value"), WeightedExposureMilestoneReviewerLengthRule(max_length=16), WeightedExposureMilestoneRequiredLabelRule(message="weighted exposure milestone needs a value")],
    )


class WeightedExposureMilestoneStore(Protocol):
    """Keeps weighted exposure milestones by code."""

    def find(self, code: str) -> WeightedExposureMilestone | None: ...

    def save(self, item: WeightedExposureMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedExposureMilestone]: ...


@dataclass
class MemoryWeightedExposureMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedExposureMilestone]
    order: list[str]

    def find(self, code: str) -> WeightedExposureMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedExposureMilestone) -> None:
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

    def list(self) -> list[WeightedExposureMilestone]:
        out: list[WeightedExposureMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_exposure_milestone_store() -> WeightedExposureMilestoneStore:
    return MemoryWeightedExposureMilestoneStore(items={}, order=[])


@dataclass
class CachedWeightedExposureMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedExposureMilestoneStore
    entries: dict[str, WeightedExposureMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedExposureMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedExposureMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedExposureMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedExposureMilestone]:
        return self.inner.list()


def new_cached_weighted_exposure_milestone_store(
    inner: MemoryWeightedExposureMilestoneStore,
    ttl: int,
    clock: Clock,
) -> WeightedExposureMilestoneStore:
    return CachedWeightedExposureMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedExposureMilestoneQuery:
    """Selects weighted exposure milestones. Empty fields match all."""

    label: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedExposureMilestone) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedExposureMilestone]) -> list[WeightedExposureMilestone]:
        matched: list[WeightedExposureMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_exposure_milestones(
    store: WeightedExposureMilestoneStore,
    query: WeightedExposureMilestoneQuery,
) -> list[WeightedExposureMilestone]:
    return query.apply(store.list())


class WeightedExposureMilestoneStep(Protocol):
    """One step of the weighted exposure milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedExposureMilestone, value: float) -> float: ...


@dataclass
class CapWeightedExposureMilestoneAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedExposureMilestone, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumWeightedExposureMilestoneAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedExposureMilestone, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LabelWeightedExposureMilestoneAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: WeightedExposureMilestone, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingWeightedExposureMilestoneAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedExposureMilestone, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentWeightedExposureMilestoneAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedExposureMilestone, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedExposureMilestoneEngine:
    """Runs the weighted exposure milestone steps in order and keeps a trace of each."""

    steps: list[WeightedExposureMilestoneStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: WeightedExposureMilestone) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedExposureMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_weighted_exposure_milestone_engine() -> WeightedExposureMilestoneEngine:
    return WeightedExposureMilestoneEngine(
        steps=[CapWeightedExposureMilestoneAdjuster(cap=30262.0), MinimumWeightedExposureMilestoneAdjuster(minimum=8.4), LabelWeightedExposureMilestoneAdjuster(factors={"east": 0.9}), RoundingWeightedExposureMilestoneAdjuster(step=0.5), PercentWeightedExposureMilestoneAdjuster(percent=-7.4)],
        trace=[],
        floor=1.2,
        ceiling=62631.5,
    )


@dataclass
class WeightedExposureMilestoneView:
    """How screens and exports show a weighted exposure milestone."""

    code_text: str
    label: str
    reviewer_text: str
    starts_at: str
    external_ref_text: str
    ceiling: str
    budget: str
    phone: str
    status_label: str


def to_weighted_exposure_milestone_view(item: WeightedExposureMilestone) -> WeightedExposureMilestoneView:
    return WeightedExposureMilestoneView(
        code_text=truncate(item.code, 40),
        label=item.label,
        reviewer_text=item.reviewer,
        starts_at=str(item.starts_at),
        external_ref_text=item.external_ref,
        ceiling=format(item.ceiling, ".2f"),
        budget=format(item.budget, ".2f"),
        phone=truncate(item.phone, 64),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_exposure_milestone_views(
    items: list[WeightedExposureMilestone],
) -> list[WeightedExposureMilestoneView]:
    views: list[WeightedExposureMilestoneView] = []
    for item in items:
        views.append(to_weighted_exposure_milestone_view(item))
    return views


def sum_weighted_exposure_milestone_view(view: WeightedExposureMilestoneView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_ceiling = float(view.ceiling)
    parsed_budget = float(view.budget)
    return float(parsed_starts_at) + parsed_ceiling + parsed_budget


@dataclass
class WeightedExposureMilestoneReport:
    """Totals of weighted exposure milestones by label."""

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


def build_weighted_exposure_milestone_report(
    title: str,
    items: list[WeightedExposureMilestone],
    clock: Clock,
) -> WeightedExposureMilestoneReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_volume()
        counts[key] = counts.get(key, 0) + 1
    return WeightedExposureMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class WeightedExposureMilestoneService:
    """Moves weighted exposure milestones through their life cycle and keeps a journal of what it did."""

    store: WeightedExposureMilestoneStore
    validator: WeightedExposureMilestoneValidator
    clock: Clock
    journal: list[str]
    engine: WeightedExposureMilestoneEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted exposure milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedExposureMilestoneStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted exposure milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedExposureMilestoneStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted exposure milestone {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_weighted_exposure_milestone_service(
    store: WeightedExposureMilestoneStore,
    clock: Clock,
) -> WeightedExposureMilestoneService:
    return WeightedExposureMilestoneService(
        store=store,
        validator=default_weighted_exposure_milestone_validator(),
        clock=clock,
        journal=[],
        engine=default_weighted_exposure_milestone_engine(),
    )


def weighted_exposure_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 48861.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 48861.0:
            break
        spent += amount
        accepted += 1
    return accepted


def weighted_exposure_milestone_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.17
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_weighted_exposure_milestone_code(code: str) -> str:
    """Puts a weighted exposure milestone code in its canonical WEM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WEM-"):
        return clean
    return f"WEM-{clean.replace(' ', '-')}"
