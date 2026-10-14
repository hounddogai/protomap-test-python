"""Weighted consumer lag milestones: the record, its validation rules, stores, calculation, views, reports, workflow,
and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedConsumerLagMilestoneStatus(StrEnum):
    """Where a weighted consumer lag milestone is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class WeightedConsumerLagMilestone:
    """A weighted consumer lag milestone. Its code is unique within a tenant."""

    code: str
    label: str
    freshness_hours: int
    visible: bool
    dataset_id: str
    ceiling: float
    timezone: str
    name: str
    grace_days: int
    status: WeightedConsumerLagMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedConsumerLagMilestoneStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: WeightedConsumerLagMilestoneStatus) -> bool:
        match self.status:
            case WeightedConsumerLagMilestoneStatus.PROPOSED:
                return next_ == WeightedConsumerLagMilestoneStatus.REJECTED
            case WeightedConsumerLagMilestoneStatus.APPROVED:
                match next_:
                    case WeightedConsumerLagMilestoneStatus.REJECTED | WeightedConsumerLagMilestoneStatus.WITHDRAWN:
                        return True
                return False
            case WeightedConsumerLagMilestoneStatus.REJECTED:
                match next_:
                    case WeightedConsumerLagMilestoneStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedConsumerLagMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted consumer lag milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_value(self) -> float:
        return round(float(self.grace_days) + float(self.freshness_hours), 2)

    def copy(self) -> WeightedConsumerLagMilestone:
        return WeightedConsumerLagMilestone(
            code=self.code,
            label=self.label,
            freshness_hours=self.freshness_hours,
            visible=self.visible,
            dataset_id=self.dataset_id,
            ceiling=self.ceiling,
            timezone=self.timezone,
            name=self.name,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_weighted_consumer_lag_milestone(code: str, label: str) -> WeightedConsumerLagMilestone:
    """Starts a weighted consumer lag milestone in status proposed."""
    return WeightedConsumerLagMilestone(
        code=code,
        label=label,
        freshness_hours=0,
        visible=False,
        dataset_id="",
        ceiling=0.0,
        timezone="",
        name="",
        grace_days=0,
        status=WeightedConsumerLagMilestoneStatus.PROPOSED,
    )


class WeightedConsumerLagMilestoneRule(Protocol):
    """A rule a weighted consumer lag milestone must pass. Check returns its problems, or none."""

    def check(self, item: WeightedConsumerLagMilestone) -> list[str]: ...


@dataclass
class WeightedConsumerLagMilestoneTimezoneLengthRule:
    max_length: int

    def check(self, item: WeightedConsumerLagMilestone) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedConsumerLagMilestoneAllowedNameRule:
    allowed: list[str]

    def check(self, item: WeightedConsumerLagMilestone) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is out of range"]
        return []


@dataclass
class WeightedConsumerLagMilestoneRequiredCodeRule:
    message: str

    def check(self, item: WeightedConsumerLagMilestone) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedConsumerLagMilestoneCodePrefixRule:
    prefix: str

    def check(self, item: WeightedConsumerLagMilestone) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedConsumerLagMilestoneValidator:
    """Runs every rule of a weighted consumer lag milestone."""

    rules: list[WeightedConsumerLagMilestoneRule]

    def validate(self, item: WeightedConsumerLagMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedConsumerLagMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedConsumerLagMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_consumer_lag_milestone_validator() -> WeightedConsumerLagMilestoneValidator:
    return WeightedConsumerLagMilestoneValidator(
        rules=[WeightedConsumerLagMilestoneTimezoneLengthRule(max_length=32), WeightedConsumerLagMilestoneAllowedNameRule(allowed=["pending"]), WeightedConsumerLagMilestoneRequiredCodeRule(message="weighted consumer lag milestone needs an entry"), WeightedConsumerLagMilestoneCodePrefixRule(prefix="OPS")],
    )


class WeightedConsumerLagMilestoneStore(Protocol):
    """Keeps weighted consumer lag milestones by code."""

    def find(self, code: str) -> WeightedConsumerLagMilestone | None: ...

    def save(self, item: WeightedConsumerLagMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedConsumerLagMilestone]: ...


@dataclass
class MemoryWeightedConsumerLagMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedConsumerLagMilestone]
    order: list[str]

    def find(self, code: str) -> WeightedConsumerLagMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedConsumerLagMilestone) -> None:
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

    def list(self) -> list[WeightedConsumerLagMilestone]:
        out: list[WeightedConsumerLagMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_consumer_lag_milestone_store() -> WeightedConsumerLagMilestoneStore:
    return MemoryWeightedConsumerLagMilestoneStore(items={}, order=[])


@dataclass
class CachedWeightedConsumerLagMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedConsumerLagMilestoneStore
    entries: dict[str, WeightedConsumerLagMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedConsumerLagMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedConsumerLagMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedConsumerLagMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedConsumerLagMilestone]:
        return self.inner.list()


def new_cached_weighted_consumer_lag_milestone_store(
    inner: MemoryWeightedConsumerLagMilestoneStore,
    ttl: int,
    clock: Clock,
) -> WeightedConsumerLagMilestoneStore:
    return CachedWeightedConsumerLagMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedConsumerLagMilestoneQuery:
    """Selects weighted consumer lag milestones. Empty fields match all."""

    label: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedConsumerLagMilestone) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedConsumerLagMilestone]) -> list[WeightedConsumerLagMilestone]:
        matched: list[WeightedConsumerLagMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_consumer_lag_milestones(
    store: WeightedConsumerLagMilestoneStore,
    query: WeightedConsumerLagMilestoneQuery,
) -> list[WeightedConsumerLagMilestone]:
    return query.apply(store.list())


class WeightedConsumerLagMilestoneStep(Protocol):
    """One step of the weighted consumer lag milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedConsumerLagMilestone, value: float) -> float: ...


@dataclass
class CapWeightedConsumerLagMilestoneAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedConsumerLagMilestone, value: float) -> float:
        return min(value, self.cap)


@dataclass
class WeightedConsumerLagMilestoneCeilingOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ceiling times {self.weight}"

    def adjust(self, item: WeightedConsumerLagMilestone, value: float) -> float:
        return value + item.ceiling * self.weight


@dataclass
class MinimumWeightedConsumerLagMilestoneAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedConsumerLagMilestone, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LabelWeightedConsumerLagMilestoneAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: WeightedConsumerLagMilestone, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class WeightedConsumerLagMilestoneEngine:
    """Runs the weighted consumer lag milestone steps in order and keeps a trace of each."""

    steps: list[WeightedConsumerLagMilestoneStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: WeightedConsumerLagMilestone) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[WeightedConsumerLagMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_weighted_consumer_lag_milestone_engine() -> WeightedConsumerLagMilestoneEngine:
    return WeightedConsumerLagMilestoneEngine(
        steps=[CapWeightedConsumerLagMilestoneAdjuster(cap=11087.0), WeightedConsumerLagMilestoneCeilingOffsetAdjuster(weight=0.84), MinimumWeightedConsumerLagMilestoneAdjuster(minimum=1.5), LabelWeightedConsumerLagMilestoneAdjuster(factors={"online": 1.34, "east": 0.98, "retail": 0.91})],
        trace=[],
        floor=0.5,
        ceiling=93885.0,
    )


@dataclass
class WeightedConsumerLagMilestoneView:
    """How screens and exports show a weighted consumer lag milestone."""

    code_text: str
    label: str
    freshness_hours_text: str
    visible: str
    dataset_id: str
    ceiling_text: str
    timezone_text: str
    name_text: str
    grace_days_text: str
    status_label: str


def to_weighted_consumer_lag_milestone_view(item: WeightedConsumerLagMilestone) -> WeightedConsumerLagMilestoneView:
    return WeightedConsumerLagMilestoneView(
        code_text=item.code,
        label=item.label,
        freshness_hours_text=str(item.freshness_hours),
        visible=f"{item.visible}",
        dataset_id=item.dataset_id,
        ceiling_text=format(item.ceiling, ".2f"),
        timezone_text=item.timezone,
        name_text=item.name,
        grace_days_text=str(item.grace_days),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_consumer_lag_milestone_views(
    items: list[WeightedConsumerLagMilestone],
) -> list[WeightedConsumerLagMilestoneView]:
    views: list[WeightedConsumerLagMilestoneView] = []
    for item in items:
        views.append(to_weighted_consumer_lag_milestone_view(item))
    return views


def sum_weighted_consumer_lag_milestone_view(view: WeightedConsumerLagMilestoneView) -> float:
    parsed_freshness_hours = int(view.freshness_hours_text)
    parsed_ceiling = float(view.ceiling_text)
    parsed_grace_days = int(view.grace_days_text)
    return float(parsed_freshness_hours) + parsed_ceiling + float(parsed_grace_days)


@dataclass
class WeightedConsumerLagMilestoneReport:
    """Totals of weighted consumer lag milestones by label."""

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


def build_weighted_consumer_lag_milestone_report(
    title: str,
    items: list[WeightedConsumerLagMilestone],
    clock: Clock,
) -> WeightedConsumerLagMilestoneReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return WeightedConsumerLagMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class WeightedConsumerLagMilestoneManager:
    """Moves weighted consumer lag milestones through their life cycle and keeps a journal of what it did."""

    store: WeightedConsumerLagMilestoneStore
    validator: WeightedConsumerLagMilestoneValidator
    clock: Clock
    journal: list[str]
    engine: WeightedConsumerLagMilestoneEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted consumer lag milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedConsumerLagMilestoneStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted consumer lag milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedConsumerLagMilestoneStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted consumer lag milestone {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_weighted_consumer_lag_milestone_manager(
    store: WeightedConsumerLagMilestoneStore,
    clock: Clock,
) -> WeightedConsumerLagMilestoneManager:
    return WeightedConsumerLagMilestoneManager(
        store=store,
        validator=default_weighted_consumer_lag_milestone_validator(),
        clock=clock,
        journal=[],
        engine=default_weighted_consumer_lag_milestone_engine(),
    )


def merge_weighted_consumer_lag_milestone_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def weighted_consumer_lag_milestone_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
