"""Schedule baselines: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.notebook.score.global_notebook_audit import classify_global_notebook_audit
from acme_data.domains.notebooks.notebook.score.pending_notebook_score import PendingNotebookScore
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class ScheduleBaselineStatus(StrEnum):
    """Where a schedule baseline is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ScheduleBaseline:
    """One schedule baseline, with what the planners need to act on it."""

    code: str
    label: str
    segment: str
    limit: int
    phone: str
    status: ScheduleBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduleBaselineStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ScheduleBaselineStatus) -> bool:
        match self.status:
            case ScheduleBaselineStatus.DRAFT:
                match next_:
                    case ScheduleBaselineStatus.SUSPENDED:
                        return True
                return False
            case ScheduleBaselineStatus.PENDING:
                match next_:
                    case ScheduleBaselineStatus.SUSPENDED | ScheduleBaselineStatus.CLOSED:
                        return True
                return False
            case ScheduleBaselineStatus.ACTIVE:
                return next_ == ScheduleBaselineStatus.SUSPENDED
            case ScheduleBaselineStatus.SUSPENDED:
                return next_ == ScheduleBaselineStatus.CLOSED
        return False

    def move_to(self, next_: ScheduleBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schedule baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'schedule baseline'} {self.code}"

    def measured_value(self) -> float:
        return float(self.limit)

    def copy(self) -> ScheduleBaseline:
        return ScheduleBaseline(
            code=self.code,
            label=self.label,
            segment=self.segment,
            limit=self.limit,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_schedule_baseline(code: str, label: str) -> ScheduleBaseline:
    """Starts a schedule baseline in status draft."""
    return ScheduleBaseline(
        code=code,
        label=label,
        segment="",
        limit=0,
        phone="",
        status=ScheduleBaselineStatus.DRAFT,
    )


class ScheduleBaselineRule(Protocol):
    """A rule a schedule baseline must pass. Check returns its problems, or none."""

    def check(self, item: ScheduleBaseline) -> list[str]: ...


@dataclass
class ScheduleBaselineRequiredCodeRule:
    message: str

    def check(self, item: ScheduleBaseline) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduleBaselinePhoneLengthRule:
    max_length: int

    def check(self, item: ScheduleBaseline) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduleBaselineRequiredSegmentRule:
    message: str

    def check(self, item: ScheduleBaseline) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduleBaselineLabelLengthRule:
    max_length: int

    def check(self, item: ScheduleBaseline) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduleBaselineValidator:
    """Runs every rule of a schedule baseline."""

    rules: list[ScheduleBaselineRule]

    def validate(self, item: ScheduleBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduleBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduleBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schedule_baseline_validator() -> ScheduleBaselineValidator:
    return ScheduleBaselineValidator(
        rules=[ScheduleBaselineRequiredCodeRule(message="schedule baseline needs a value"), ScheduleBaselinePhoneLengthRule(max_length=255), ScheduleBaselineRequiredSegmentRule(message="schedule baseline needs a value"), ScheduleBaselineLabelLengthRule(max_length=3600)],
    )


class ScheduleBaselineStore(Protocol):
    """Keeps schedule baselines by code."""

    def find(self, code: str) -> ScheduleBaseline | None: ...

    def save(self, item: ScheduleBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduleBaseline]: ...


@dataclass
class MemoryScheduleBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduleBaseline]
    order: list[str]

    def find(self, code: str) -> ScheduleBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduleBaseline) -> None:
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

    def list(self) -> list[ScheduleBaseline]:
        out: list[ScheduleBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schedule_baseline_store() -> ScheduleBaselineStore:
    return MemoryScheduleBaselineStore(items={}, order=[])


@dataclass
class CachedScheduleBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduleBaselineStore
    entries: dict[str, ScheduleBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduleBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduleBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduleBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduleBaseline]:
        return self.inner.list()


def new_cached_schedule_baseline_store(
    inner: MemoryScheduleBaselineStore,
    ttl: int,
    clock: Clock,
) -> ScheduleBaselineStore:
    return CachedScheduleBaselineStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ScheduleBaselineQuery:
    """Selects schedule baselines. Empty fields match all."""

    segment: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduleBaseline) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduleBaseline]) -> list[ScheduleBaseline]:
        matched: list[ScheduleBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schedule_baselines(store: ScheduleBaselineStore, query: ScheduleBaselineQuery) -> list[ScheduleBaseline]:
    return query.apply(store.list())


class ScheduleBaselineAdjuster(Protocol):
    """One step of the schedule baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduleBaseline, value: float) -> float: ...


@dataclass
class MinimumScheduleBaselineAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduleBaseline, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapScheduleBaselineAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduleBaseline, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ScheduleBaselineLimitOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus limit times {self.weight}"

    def adjust(self, item: ScheduleBaseline, value: float) -> float:
        return value + float(item.limit) * self.weight


@dataclass
class SegmentScheduleBaselineAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: ScheduleBaseline, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingScheduleBaselineAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduleBaseline, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentScheduleBaselineAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduleBaseline, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduleBaselineEngine:
    """Runs the schedule baseline steps in order and keeps a trace of each."""

    steps: list[ScheduleBaselineAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ScheduleBaseline) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[ScheduleBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_schedule_baseline_engine() -> ScheduleBaselineEngine:
    return ScheduleBaselineEngine(
        steps=[MinimumScheduleBaselineAdjuster(minimum=35.5), CapScheduleBaselineAdjuster(cap=31418.0), ScheduleBaselineLimitOffsetAdjuster(weight=0.62), SegmentScheduleBaselineAdjuster(factors={"south": 1.21, "north": 1.1}), RoundingScheduleBaselineAdjuster(step=1.0), PercentScheduleBaselineAdjuster(percent=-14.9)],
        trace=[],
        floor=4.7,
        ceiling=25005.6,
    )


@dataclass
class ScheduleBaselineView:
    """How screens and exports show a schedule baseline."""

    code: str
    label_text: str
    segment: str
    limit: str
    phone_text: str
    status_label: str


def to_schedule_baseline_view(item: ScheduleBaseline) -> ScheduleBaselineView:
    return ScheduleBaselineView(
        code=item.code,
        label_text=item.label,
        segment=truncate(item.segment, 40),
        limit=str(item.limit),
        phone_text=item.phone,
        status_label=f"{item.status}".upper(),
    )


def to_schedule_baseline_views(items: list[ScheduleBaseline]) -> list[ScheduleBaselineView]:
    views: list[ScheduleBaselineView] = []
    for item in items:
        views.append(to_schedule_baseline_view(item))
    return views


def sum_schedule_baseline_view(view: ScheduleBaselineView) -> float:
    parsed_limit = int(view.limit)
    return float(parsed_limit)


@dataclass
class ScheduleBaselineManager:
    """Moves schedule baselines through their life cycle and keeps a journal of what it did."""

    store: ScheduleBaselineStore
    validator: ScheduleBaselineValidator
    clock: Clock
    journal: list[str]
    engine: ScheduleBaselineEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schedule baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduleBaselineStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schedule baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduleBaselineStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schedule baseline {code} not found")
        result = self.engine.run(item)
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


def new_schedule_baseline_manager(store: ScheduleBaselineStore, clock: Clock) -> ScheduleBaselineManager:
    return ScheduleBaselineManager(
        store=store,
        validator=default_schedule_baseline_validator(),
        clock=clock,
        journal=[],
        engine=default_schedule_baseline_engine(),
    )


def normalize_schedule_baseline_code(code: str) -> str:
    """Puts a schedule baseline code in its canonical SB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SB-"):
        return clean
    return f"SB-{clean.replace(' ', '-')}"


def schedule_baseline_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 52766.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 52766.0:
            break
        spent += amount
        accepted += 1
    return accepted


def schedule_baseline_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def summarize_pending_notebook_scores_for_baseline(items: list[PendingNotebookScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_schedule_baselines_from_score(items: list[PendingNotebookScore]) -> list[ScheduleBaseline]:
    out: list[ScheduleBaseline] = []
    for item in items:
        derived = new_schedule_baseline(item.code + "-plan", item.label())
        out.append(derived)
    return out


def project_schedule_baseline(item: ScheduleBaseline) -> str:
    return classify_global_notebook_audit(item.measured_value())
