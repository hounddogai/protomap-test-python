"""Rollback drafts: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RollbackDraftStatus(StrEnum):
    """Where a rollback draft is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RollbackDraft:
    """A rollback draft as the rollback team keeps it."""

    code: str
    name: str
    visible: bool
    amount: float
    model_id: str
    job_id: str
    title: str
    status: RollbackDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollbackDraftStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RollbackDraftStatus) -> bool:
        match self.status:
            case RollbackDraftStatus.PLANNED:
                return next_ == RollbackDraftStatus.SCHEDULED
            case RollbackDraftStatus.SCHEDULED:
                match next_:
                    case RollbackDraftStatus.COMPLETED:
                        return True
                return False
            case RollbackDraftStatus.IN_PROGRESS:
                return next_ == RollbackDraftStatus.COMPLETED or next_ == RollbackDraftStatus.CANCELLED
            case RollbackDraftStatus.COMPLETED:
                return next_ == RollbackDraftStatus.CANCELLED
        return False

    def move_to(self, next_: RollbackDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rollback draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> RollbackDraft:
        return RollbackDraft(
            code=self.code,
            name=self.name,
            visible=self.visible,
            amount=self.amount,
            model_id=self.model_id,
            job_id=self.job_id,
            title=self.title,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_rollback_draft(code: str, name: str) -> RollbackDraft:
    """Starts a rollback draft in status planned."""
    return RollbackDraft(
        code=code,
        name=name,
        visible=False,
        amount=0.0,
        model_id="",
        job_id="",
        title="",
        status=RollbackDraftStatus.PLANNED,
    )


class RollbackDraftRule(Protocol):
    """A rule a rollback draft must pass. Check returns its problems, or none."""

    def check(self, item: RollbackDraft) -> list[str]: ...


@dataclass
class RollbackDraftRequiredModelIdRule:
    message: str

    def check(self, item: RollbackDraft) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class RollbackDraftRequiredNameRule:
    message: str

    def check(self, item: RollbackDraft) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class RollbackDraftCodeLengthRule:
    max_length: int

    def check(self, item: RollbackDraft) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollbackDraftRequiredJobIdRule:
    message: str

    def check(self, item: RollbackDraft) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class RollbackDraftAmountRangeRule:
    min: float
    max: float

    def check(self, item: RollbackDraft) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class RollbackDraftJobIdLengthRule:
    max_length: int

    def check(self, item: RollbackDraft) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollbackDraftValidator:
    """Runs every rule of a rollback draft."""

    rules: list[RollbackDraftRule]

    def validate(self, item: RollbackDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollbackDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollbackDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rollback_draft_validator() -> RollbackDraftValidator:
    return RollbackDraftValidator(
        rules=[RollbackDraftRequiredModelIdRule(message="rollback draft needs an entry"), RollbackDraftRequiredNameRule(message="rollback draft needs this field"), RollbackDraftCodeLengthRule(max_length=64), RollbackDraftRequiredJobIdRule(message="rollback draft needs a value"), RollbackDraftAmountRangeRule(min=7.0, max=2602.8), RollbackDraftJobIdLengthRule(max_length=255)],
    )


class RollbackDraftStore(Protocol):
    """Keeps rollback drafts by code."""

    def find(self, code: str) -> RollbackDraft | None: ...

    def save(self, item: RollbackDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollbackDraft]: ...


@dataclass
class MemoryRollbackDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollbackDraft]
    order: list[str]

    def find(self, code: str) -> RollbackDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollbackDraft) -> None:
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

    def list(self) -> list[RollbackDraft]:
        out: list[RollbackDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rollback_draft_store() -> RollbackDraftStore:
    return MemoryRollbackDraftStore(items={}, order=[])


@dataclass
class CachedRollbackDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollbackDraftStore
    entries: dict[str, RollbackDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollbackDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollbackDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollbackDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollbackDraft]:
        return self.inner.list()


def new_cached_rollback_draft_store(inner: MemoryRollbackDraftStore, ttl: int, clock: Clock) -> RollbackDraftStore:
    return CachedRollbackDraftStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RollbackDraftQuery:
    """Selects rollback drafts. Empty fields match all."""

    name: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollbackDraft) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollbackDraft]) -> list[RollbackDraft]:
        matched: list[RollbackDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rollback_drafts(store: RollbackDraftStore, query: RollbackDraftQuery) -> list[RollbackDraft]:
    return query.apply(store.list())


class RollbackDraftAdjuster(Protocol):
    """One step of the rollback draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollbackDraft, value: float) -> float: ...


@dataclass
class PercentRollbackDraftAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollbackDraft, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RollbackDraftAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: RollbackDraft, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class TieredRollbackDraftAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollbackDraft, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapRollbackDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollbackDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RollbackDraftEngine:
    """Runs the rollback draft steps in order and keeps a trace of each."""

    steps: list[RollbackDraftAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RollbackDraft) -> float:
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

    def evaluate_all(self, items: list[RollbackDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_rollback_draft_engine() -> RollbackDraftEngine:
    return RollbackDraftEngine(
        steps=[PercentRollbackDraftAdjuster(percent=-1.6), RollbackDraftAmountOffsetAdjuster(weight=1.51), TieredRollbackDraftAdjuster(bounds=[2244.0, 8025.0], rates=[0.99, 1.03]), CapRollbackDraftAdjuster(cap=20477.0)],
        trace=[],
        floor=4.7,
        ceiling=8820.9,
    )


@dataclass
class RollbackDraftView:
    """How screens and exports show a rollback draft."""

    code: str
    name: str
    visible_text: str
    amount: str
    model_id: str
    job_id: str
    title_text: str
    status_label: str


def to_rollback_draft_view(item: RollbackDraft) -> RollbackDraftView:
    return RollbackDraftView(
        code=item.code,
        name=truncate(item.name, 120),
        visible_text=f"{item.visible}",
        amount=format(item.amount, ".2f"),
        model_id=item.model_id,
        job_id=item.job_id,
        title_text=truncate(item.title, 40),
        status_label=f"{item.status}".upper(),
    )


def to_rollback_draft_views(items: list[RollbackDraft]) -> list[RollbackDraftView]:
    views: list[RollbackDraftView] = []
    for item in items:
        views.append(to_rollback_draft_view(item))
    return views


def sum_rollback_draft_view(view: RollbackDraftView) -> float:
    parsed_amount = float(view.amount)
    return parsed_amount


@dataclass
class RollbackDraftReport:
    """Totals of rollback drafts by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_rollback_draft_report(title: str, items: list[RollbackDraft], clock: Clock) -> RollbackDraftReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return RollbackDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RollbackDraftDesk:
    """Moves rollback drafts through their life cycle and keeps a journal of what it did."""

    store: RollbackDraftStore
    validator: RollbackDraftValidator
    clock: Clock
    journal: list[str]
    engine: RollbackDraftEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rollback draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollbackDraftStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rollback draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollbackDraftStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rollback draft {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_rollback_draft_desk(store: RollbackDraftStore, clock: Clock) -> RollbackDraftDesk:
    return RollbackDraftDesk(
        store=store,
        validator=default_rollback_draft_validator(),
        clock=clock,
        journal=[],
        engine=default_rollback_draft_engine(),
    )


def classify_rollback_draft(score: float) -> str:
    """Names the band a rollback draft score falls in."""
    if score < 8.4:
        return "ok"
    if score < 32.2:
        return "low"
    if score < 44.1:
        return "watch"
    if score < 53.1:
        return "medium"
    return "high"


def probe_rollback_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rollback-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def rollback_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.04
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
