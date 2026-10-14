"""Weighted shadow milestones: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.evaluation.record_item.rolling_evaluation_record import (
    RollingEvaluationRecord,
    classify_rolling_evaluation_record,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedShadowMilestoneStatus(StrEnum):
    """Where a weighted shadow milestone is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class WeightedShadowMilestone:
    """The record of a weighted shadow milestone and its current status."""

    code: str
    title: str
    pinned: bool
    rate: float
    visible: bool
    grace_days: int
    drift: float
    source: str
    status: WeightedShadowMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedShadowMilestoneStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedShadowMilestoneStatus) -> bool:
        match self.status:
            case WeightedShadowMilestoneStatus.REQUESTED:
                match next_:
                    case WeightedShadowMilestoneStatus.GRANTED | WeightedShadowMilestoneStatus.EXPIRED:
                        return True
                return False
            case WeightedShadowMilestoneStatus.GRANTED:
                return next_ == WeightedShadowMilestoneStatus.EXPIRED
            case WeightedShadowMilestoneStatus.REVOKED:
                return next_ == WeightedShadowMilestoneStatus.EXPIRED
        return False

    def move_to(self, next_: WeightedShadowMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted shadow milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_exposure(self) -> float:
        return round(self.rate * self.drift, 2)

    def copy(self) -> WeightedShadowMilestone:
        return WeightedShadowMilestone(
            code=self.code,
            title=self.title,
            pinned=self.pinned,
            rate=self.rate,
            visible=self.visible,
            grace_days=self.grace_days,
            drift=self.drift,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_weighted_shadow_milestone(code: str, title: str) -> WeightedShadowMilestone:
    """Starts a weighted shadow milestone in status requested."""
    return WeightedShadowMilestone(
        code=code,
        title=title,
        pinned=False,
        rate=0.0,
        visible=False,
        grace_days=0,
        drift=0.0,
        source="",
        status=WeightedShadowMilestoneStatus.REQUESTED,
    )


class WeightedShadowMilestoneRule(Protocol):
    """A rule a weighted shadow milestone must pass. Check returns its problems, or none."""

    def check(self, item: WeightedShadowMilestone) -> list[str]: ...


@dataclass
class WeightedShadowMilestonePinnedGuardRule:
    limit: float

    def check(self, item: WeightedShadowMilestone) -> list[str]:
        if item.pinned and item.rate > self.limit:
            return [f"rate {item.rate} exceeds {self.limit} while pinned"]
        return []


@dataclass
class WeightedShadowMilestoneRateRangeRule:
    min: float
    max: float

    def check(self, item: WeightedShadowMilestone) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class WeightedShadowMilestoneRequiredTitleRule:
    message: str

    def check(self, item: WeightedShadowMilestone) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedShadowMilestoneCodeLengthRule:
    max_length: int

    def check(self, item: WeightedShadowMilestone) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedShadowMilestoneRequiredSourceRule:
    message: str

    def check(self, item: WeightedShadowMilestone) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedShadowMilestoneValidator:
    """Runs every rule of a weighted shadow milestone."""

    rules: list[WeightedShadowMilestoneRule]

    def validate(self, item: WeightedShadowMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedShadowMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedShadowMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_shadow_milestone_validator() -> WeightedShadowMilestoneValidator:
    return WeightedShadowMilestoneValidator(
        rules=[WeightedShadowMilestonePinnedGuardRule(limit=5.1), WeightedShadowMilestoneRateRangeRule(min=6.4, max=1835.6), WeightedShadowMilestoneRequiredTitleRule(message="weighted shadow milestone needs this field"), WeightedShadowMilestoneCodeLengthRule(max_length=1000), WeightedShadowMilestoneRequiredSourceRule(message="weighted shadow milestone needs a value")],
    )


class WeightedShadowMilestoneStore(Protocol):
    """Keeps weighted shadow milestones by code."""

    def find(self, code: str) -> WeightedShadowMilestone | None: ...

    def save(self, item: WeightedShadowMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedShadowMilestone]: ...


@dataclass
class MemoryWeightedShadowMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedShadowMilestone]
    order: list[str]

    def find(self, code: str) -> WeightedShadowMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedShadowMilestone) -> None:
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

    def list(self) -> list[WeightedShadowMilestone]:
        out: list[WeightedShadowMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_shadow_milestone_store() -> WeightedShadowMilestoneStore:
    return MemoryWeightedShadowMilestoneStore(items={}, order=[])


@dataclass
class CachedWeightedShadowMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedShadowMilestoneStore
    entries: dict[str, WeightedShadowMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedShadowMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedShadowMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedShadowMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedShadowMilestone]:
        return self.inner.list()


def new_cached_weighted_shadow_milestone_store(
    inner: MemoryWeightedShadowMilestoneStore,
    ttl: int,
    clock: Clock,
) -> WeightedShadowMilestoneStore:
    return CachedWeightedShadowMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedShadowMilestoneQuery:
    """Selects weighted shadow milestones. Empty fields match all."""

    source: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedShadowMilestone) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedShadowMilestone]) -> list[WeightedShadowMilestone]:
        matched: list[WeightedShadowMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_shadow_milestones(
    store: WeightedShadowMilestoneStore,
    query: WeightedShadowMilestoneQuery,
) -> list[WeightedShadowMilestone]:
    return query.apply(store.list())


class WeightedShadowMilestoneStep(Protocol):
    """One step of the weighted shadow milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedShadowMilestone, value: float) -> float: ...


@dataclass
class RoundingWeightedShadowMilestoneAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedShadowMilestone, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentWeightedShadowMilestoneAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedShadowMilestone, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedShadowMilestoneDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: WeightedShadowMilestone, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class SourceWeightedShadowMilestoneAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: WeightedShadowMilestone, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class WeightedShadowMilestoneEngine:
    """Runs the weighted shadow milestone steps in order and keeps a trace of each."""

    steps: list[WeightedShadowMilestoneStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: WeightedShadowMilestone) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[WeightedShadowMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_weighted_shadow_milestone_engine() -> WeightedShadowMilestoneEngine:
    return WeightedShadowMilestoneEngine(
        steps=[RoundingWeightedShadowMilestoneAdjuster(step=0.25), PercentWeightedShadowMilestoneAdjuster(percent=1.7), WeightedShadowMilestoneDriftOffsetAdjuster(weight=0.15), SourceWeightedShadowMilestoneAdjuster(factors={"east": 0.99, "online": 1.32, "south": 1.12})],
        trace=[],
        floor=1.7,
        ceiling=40088.2,
    )


@dataclass
class WeightedShadowMilestoneView:
    """How screens and exports show a weighted shadow milestone."""

    code_text: str
    title: str
    pinned: str
    rate: str
    visible: str
    grace_days: str
    drift_text: str
    source_text: str
    status_label: str


def to_weighted_shadow_milestone_view(item: WeightedShadowMilestone) -> WeightedShadowMilestoneView:
    return WeightedShadowMilestoneView(
        code_text=item.code,
        title=item.title,
        pinned=f"{item.pinned}",
        rate=format(item.rate, ".2f"),
        visible=f"{item.visible}",
        grace_days=str(item.grace_days),
        drift_text=format(item.drift, ".2f"),
        source_text=truncate(item.source, 40),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_shadow_milestone_views(items: list[WeightedShadowMilestone]) -> list[WeightedShadowMilestoneView]:
    views: list[WeightedShadowMilestoneView] = []
    for item in items:
        views.append(to_weighted_shadow_milestone_view(item))
    return views


def sum_weighted_shadow_milestone_view(view: WeightedShadowMilestoneView) -> float:
    parsed_rate = float(view.rate)
    parsed_grace_days = int(view.grace_days)
    parsed_drift = float(view.drift_text)
    return parsed_rate + float(parsed_grace_days) + parsed_drift


@dataclass
class WeightedShadowMilestoneReport:
    """Totals of weighted shadow milestones by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_weighted_shadow_milestone_report(
    title: str,
    items: list[WeightedShadowMilestone],
    clock: Clock,
) -> WeightedShadowMilestoneReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return WeightedShadowMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class WeightedShadowMilestoneCoordinator:
    """Moves weighted shadow milestones through their life cycle and keeps a journal of what it did."""

    store: WeightedShadowMilestoneStore
    validator: WeightedShadowMilestoneValidator
    clock: Clock
    journal: list[str]
    engine: WeightedShadowMilestoneEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted shadow milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedShadowMilestoneStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted shadow milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedShadowMilestoneStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted shadow milestone {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_weighted_shadow_milestone_coordinator(
    store: WeightedShadowMilestoneStore,
    clock: Clock,
) -> WeightedShadowMilestoneCoordinator:
    return WeightedShadowMilestoneCoordinator(
        store=store,
        validator=default_weighted_shadow_milestone_validator(),
        clock=clock,
        journal=[],
        engine=default_weighted_shadow_milestone_engine(),
    )


def weighted_shadow_milestone_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def weighted_shadow_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 71573.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 71573.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_rolling_evaluation_records_for_milestone(items: list[RollingEvaluationRecord]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_weighted_shadow_milestones_from_record(
    items: list[RollingEvaluationRecord],
) -> list[WeightedShadowMilestone]:
    out: list[WeightedShadowMilestone] = []
    for item in items:
        derived = new_weighted_shadow_milestone(item.code + "-copy", item.label())
        out.append(derived)
    return out


def summarize_weighted_shadow_milestone(item: WeightedShadowMilestone) -> str:
    return classify_rolling_evaluation_record(item.effective_exposure())
