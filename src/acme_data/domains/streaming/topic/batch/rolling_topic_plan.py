"""Rolling topic plans: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RollingTopicPlanStatus(StrEnum):
    """Where a rolling topic plan is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RollingTopicPlan:
    """A rolling topic plan as the topic team keeps it."""

    code: str
    title: str
    notes: str
    maximum: float
    archived: bool
    name: str
    ends_at: int
    active: bool
    model_id: str
    accuracy: float
    status: RollingTopicPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingTopicPlanStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RollingTopicPlanStatus) -> bool:
        match self.status:
            case RollingTopicPlanStatus.PLANNED:
                return next_ == RollingTopicPlanStatus.CANCELLED
            case RollingTopicPlanStatus.SCHEDULED:
                return next_ == RollingTopicPlanStatus.IN_PROGRESS or next_ == RollingTopicPlanStatus.COMPLETED
            case RollingTopicPlanStatus.IN_PROGRESS:
                return next_ == RollingTopicPlanStatus.COMPLETED or next_ == RollingTopicPlanStatus.CANCELLED
            case RollingTopicPlanStatus.COMPLETED:
                match next_:
                    case RollingTopicPlanStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingTopicPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling topic plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'rolling topic plan'} {self.code}"

    def weighted_load(self) -> float:
        return round(self.accuracy * float(self.ends_at), 2)

    def copy(self) -> RollingTopicPlan:
        return RollingTopicPlan(
            code=self.code,
            title=self.title,
            notes=self.notes,
            maximum=self.maximum,
            archived=self.archived,
            name=self.name,
            ends_at=self.ends_at,
            active=self.active,
            model_id=self.model_id,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_rolling_topic_plan(code: str, title: str) -> RollingTopicPlan:
    """Starts a rolling topic plan in status planned."""
    return RollingTopicPlan(
        code=code,
        title=title,
        notes="",
        maximum=0.0,
        archived=False,
        name="",
        ends_at=0,
        active=False,
        model_id="",
        accuracy=0.0,
        status=RollingTopicPlanStatus.PLANNED,
    )


class RollingTopicPlanRule(Protocol):
    """A rule a rolling topic plan must pass. Check returns its problems, or none."""

    def check(self, item: RollingTopicPlan) -> list[str]: ...


@dataclass
class RollingTopicPlanTitleLengthRule:
    max_length: int

    def check(self, item: RollingTopicPlan) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingTopicPlanAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: RollingTopicPlan) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class RollingTopicPlanNotesLengthRule:
    max_length: int

    def check(self, item: RollingTopicPlan) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingTopicPlanAllowedNameRule:
    allowed: list[str]

    def check(self, item: RollingTopicPlan) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is missing"]
        return []


@dataclass
class RollingTopicPlanMaximumRangeRule:
    min: float
    max: float

    def check(self, item: RollingTopicPlan) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingTopicPlanValidator:
    """Runs every rule of a rolling topic plan."""

    rules: list[RollingTopicPlanRule]

    def validate(self, item: RollingTopicPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingTopicPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingTopicPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_topic_plan_validator() -> RollingTopicPlanValidator:
    return RollingTopicPlanValidator(
        rules=[RollingTopicPlanTitleLengthRule(max_length=80), RollingTopicPlanAccuracyRangeRule(min=0.6, max=826.4), RollingTopicPlanNotesLengthRule(max_length=86400), RollingTopicPlanAllowedNameRule(allowed=["pending", "default"]), RollingTopicPlanMaximumRangeRule(min=8.0, max=2797.8)],
    )


class RollingTopicPlanStore(Protocol):
    """Keeps rolling topic plans by code."""

    def find(self, code: str) -> RollingTopicPlan | None: ...

    def save(self, item: RollingTopicPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingTopicPlan]: ...


@dataclass
class MemoryRollingTopicPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingTopicPlan]
    order: list[str]

    def find(self, code: str) -> RollingTopicPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingTopicPlan) -> None:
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

    def list(self) -> list[RollingTopicPlan]:
        out: list[RollingTopicPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_topic_plan_store() -> RollingTopicPlanStore:
    return MemoryRollingTopicPlanStore(items={}, order=[])


@dataclass
class CachedRollingTopicPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingTopicPlanStore
    entries: dict[str, RollingTopicPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingTopicPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingTopicPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingTopicPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingTopicPlan]:
        return self.inner.list()


def new_cached_rolling_topic_plan_store(
    inner: MemoryRollingTopicPlanStore,
    ttl: int,
    clock: Clock,
) -> RollingTopicPlanStore:
    return CachedRollingTopicPlanStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RollingTopicPlanQuery:
    """Selects rolling topic plans. Empty fields match all."""

    title: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingTopicPlan) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingTopicPlan]) -> list[RollingTopicPlan]:
        matched: list[RollingTopicPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_topic_plans(store: RollingTopicPlanStore, query: RollingTopicPlanQuery) -> list[RollingTopicPlan]:
    return query.apply(store.list())


class RollingTopicPlanFactor(Protocol):
    """One step of the rolling topic plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingTopicPlan, value: float) -> float: ...


@dataclass
class TitleRollingTopicPlanAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: RollingTopicPlan, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapRollingTopicPlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingTopicPlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedRollingTopicPlanAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingTopicPlan, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RollingTopicPlanEngine:
    """Runs the rolling topic plan steps in order and keeps a trace of each."""

    steps: list[RollingTopicPlanFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RollingTopicPlan) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[RollingTopicPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_rolling_topic_plan_engine(flags: Registry) -> RollingTopicPlanEngine:
    return RollingTopicPlanEngine(
        steps=[TitleRollingTopicPlanAdjuster(factors={"retail": 0.95, "east": 1.35}), CapRollingTopicPlanAdjuster(cap=3218.0), FlaggedRollingTopicPlanAdjuster(flags=flags, flag="rolling-topic-plan-scheduled", percent=-4.4)],
        trace=[],
        floor=3.4,
        ceiling=30422.7,
    )


@dataclass
class RollingTopicPlanView:
    """How screens and exports show a rolling topic plan."""

    code_text: str
    title: str
    notes: str
    maximum_text: str
    archived: str
    name: str
    ends_at: str
    active_text: str
    model_id: str
    accuracy: str
    status_label: str


def to_rolling_topic_plan_view(item: RollingTopicPlan) -> RollingTopicPlanView:
    return RollingTopicPlanView(
        code_text=item.code,
        title=item.title,
        notes=item.notes,
        maximum_text=format(item.maximum, ".2f"),
        archived=f"{item.archived}",
        name=item.name,
        ends_at=str(item.ends_at),
        active_text=f"{item.active}",
        model_id=truncate(item.model_id, 64),
        accuracy=format(item.accuracy, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_topic_plan_views(items: list[RollingTopicPlan]) -> list[RollingTopicPlanView]:
    views: list[RollingTopicPlanView] = []
    for item in items:
        views.append(to_rolling_topic_plan_view(item))
    return views


def sum_rolling_topic_plan_view(view: RollingTopicPlanView) -> float:
    parsed_maximum = float(view.maximum_text)
    parsed_ends_at = int(view.ends_at)
    parsed_accuracy = float(view.accuracy)
    return parsed_maximum + float(parsed_ends_at) + parsed_accuracy


@dataclass
class RollingTopicPlanReport:
    """Totals of rolling topic plans by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_rolling_topic_plan_report(
    title: str,
    items: list[RollingTopicPlan],
    clock: Clock,
) -> RollingTopicPlanReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return RollingTopicPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RollingTopicPlanManager:
    """Moves rolling topic plans through their life cycle and keeps a journal of what it did."""

    store: RollingTopicPlanStore
    validator: RollingTopicPlanValidator
    clock: Clock
    journal: list[str]
    engine: RollingTopicPlanEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling topic plan {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingTopicPlanStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling topic plan {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingTopicPlanStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling topic plan {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_rolling_topic_plan_manager(
    store: RollingTopicPlanStore,
    clock: Clock,
    flags: Registry,
) -> RollingTopicPlanManager:
    return RollingTopicPlanManager(
        store=store,
        validator=default_rolling_topic_plan_validator(),
        clock=clock,
        journal=[],
        engine=default_rolling_topic_plan_engine(flags),
    )


def rolling_topic_plan_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def normalize_rolling_topic_plan_code(code: str) -> str:
    """Puts a rolling topic plan code in its canonical RTP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RTP-"):
        return clean
    return f"RTP-{clean.replace(' ', '-')}"


def rolling_topic_plan_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400
