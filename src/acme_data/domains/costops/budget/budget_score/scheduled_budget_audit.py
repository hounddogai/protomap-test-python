"""Scheduled budget audits: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class ScheduledBudgetAuditStatus(StrEnum):
    """Where a scheduled budget audit is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ScheduledBudgetAudit:
    """The record of a scheduled budget audit and its current status."""

    code: str
    label: str
    attempts: int
    cost: float
    currency: str
    dataset_id: str
    window_days: int
    segment: str
    model_id: str
    schema_version: int
    floor_value: float
    status: ScheduledBudgetAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledBudgetAuditStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ScheduledBudgetAuditStatus) -> bool:
        match self.status:
            case ScheduledBudgetAuditStatus.NEW:
                return next_ == ScheduledBudgetAuditStatus.RUNNING or next_ == ScheduledBudgetAuditStatus.FAILED
            case ScheduledBudgetAuditStatus.QUEUED:
                match next_:
                    case ScheduledBudgetAuditStatus.RUNNING | ScheduledBudgetAuditStatus.DONE:
                        return True
                return False
            case ScheduledBudgetAuditStatus.RUNNING:
                return next_ == ScheduledBudgetAuditStatus.DONE or next_ == ScheduledBudgetAuditStatus.FAILED
            case ScheduledBudgetAuditStatus.DONE:
                match next_:
                    case ScheduledBudgetAuditStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledBudgetAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled budget audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def net_value(self) -> float:
        return round(float(self.window_days) * float(self.attempts), 2)

    def copy(self) -> ScheduledBudgetAudit:
        return ScheduledBudgetAudit(
            code=self.code,
            label=self.label,
            attempts=self.attempts,
            cost=self.cost,
            currency=self.currency,
            dataset_id=self.dataset_id,
            window_days=self.window_days,
            segment=self.segment,
            model_id=self.model_id,
            schema_version=self.schema_version,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_scheduled_budget_audit(code: str, label: str) -> ScheduledBudgetAudit:
    """Starts a scheduled budget audit in status new."""
    return ScheduledBudgetAudit(
        code=code,
        label=label,
        attempts=0,
        cost=0.0,
        currency="",
        dataset_id="",
        window_days=0,
        segment="",
        model_id="",
        schema_version=0,
        floor_value=0.0,
        status=ScheduledBudgetAuditStatus.NEW,
    )


class ScheduledBudgetAuditRule(Protocol):
    """A rule a scheduled budget audit must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledBudgetAudit) -> list[str]: ...


@dataclass
class ScheduledBudgetAuditWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledBudgetAudit) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledBudgetAuditCostRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledBudgetAudit) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class ScheduledBudgetAuditAllowedLabelRule:
    allowed: list[str]

    def check(self, item: ScheduledBudgetAudit) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is too long"]
        return []


@dataclass
class ScheduledBudgetAuditAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledBudgetAudit) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledBudgetAuditRequiredCodeRule:
    message: str

    def check(self, item: ScheduledBudgetAudit) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledBudgetAuditValidator:
    """Runs every rule of a scheduled budget audit."""

    rules: list[ScheduledBudgetAuditRule]

    def validate(self, item: ScheduledBudgetAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledBudgetAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledBudgetAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_budget_audit_validator() -> ScheduledBudgetAuditValidator:
    return ScheduledBudgetAuditValidator(
        rules=[ScheduledBudgetAuditWindowDaysRangeRule(min=3600, max=86400), ScheduledBudgetAuditCostRangeRule(min=7.2, max=3873.3), ScheduledBudgetAuditAllowedLabelRule(allowed=["strict"]), ScheduledBudgetAuditAttemptsRangeRule(min=16, max=32), ScheduledBudgetAuditRequiredCodeRule(message="scheduled budget audit needs a value")],
    )


class ScheduledBudgetAuditStore(Protocol):
    """Keeps scheduled budget audits by code."""

    def find(self, code: str) -> ScheduledBudgetAudit | None: ...

    def save(self, item: ScheduledBudgetAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledBudgetAudit]: ...


@dataclass
class MemoryScheduledBudgetAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledBudgetAudit]
    order: list[str]

    def find(self, code: str) -> ScheduledBudgetAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledBudgetAudit) -> None:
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

    def list(self) -> list[ScheduledBudgetAudit]:
        out: list[ScheduledBudgetAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_budget_audit_store() -> ScheduledBudgetAuditStore:
    return MemoryScheduledBudgetAuditStore(items={}, order=[])


@dataclass
class CachedScheduledBudgetAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledBudgetAuditStore
    entries: dict[str, ScheduledBudgetAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledBudgetAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledBudgetAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledBudgetAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledBudgetAudit]:
        return self.inner.list()


def new_cached_scheduled_budget_audit_store(
    inner: MemoryScheduledBudgetAuditStore,
    ttl: int,
    clock: Clock,
) -> ScheduledBudgetAuditStore:
    return CachedScheduledBudgetAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledBudgetAuditQuery:
    """Selects scheduled budget audits. Empty fields match all."""

    segment: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledBudgetAudit) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledBudgetAudit]) -> list[ScheduledBudgetAudit]:
        matched: list[ScheduledBudgetAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_budget_audits(
    store: ScheduledBudgetAuditStore,
    query: ScheduledBudgetAuditQuery,
) -> list[ScheduledBudgetAudit]:
    return query.apply(store.list())


class ScheduledBudgetAuditModifier(Protocol):
    """One step of the scheduled budget audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledBudgetAudit, value: float) -> float: ...


@dataclass
class PercentScheduledBudgetAuditAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledBudgetAudit, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingScheduledBudgetAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledBudgetAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapScheduledBudgetAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledBudgetAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedScheduledBudgetAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledBudgetAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SegmentScheduledBudgetAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: ScheduledBudgetAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ScheduledBudgetAuditEngine:
    """Runs the scheduled budget audit steps in order and keeps a trace of each."""

    steps: list[ScheduledBudgetAuditModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ScheduledBudgetAudit) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[ScheduledBudgetAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_scheduled_budget_audit_engine(flags: Registry) -> ScheduledBudgetAuditEngine:
    return ScheduledBudgetAuditEngine(
        steps=[PercentScheduledBudgetAuditAdjuster(percent=21.5), RoundingScheduledBudgetAuditAdjuster(step=5.0), CapScheduledBudgetAuditAdjuster(cap=49319.0), FlaggedScheduledBudgetAuditAdjuster(flags=flags, flag="scheduled-budget-audit-weighted", percent=8.7), SegmentScheduledBudgetAuditAdjuster(factors={"online": 1.13, "retail": 1.07})],
        trace=[],
        floor=3.8,
        ceiling=79774.6,
    )


@dataclass
class ScheduledBudgetAuditView:
    """How screens and exports show a scheduled budget audit."""

    code_text: str
    label: str
    attempts: str
    cost_text: str
    currency: str
    dataset_id_text: str
    window_days_text: str
    segment_text: str
    model_id_text: str
    schema_version: str
    floor_value: str
    status_label: str


def to_scheduled_budget_audit_view(item: ScheduledBudgetAudit) -> ScheduledBudgetAuditView:
    return ScheduledBudgetAuditView(
        code_text=truncate(item.code, 120),
        label=item.label,
        attempts=str(item.attempts),
        cost_text=format(item.cost, ".2f"),
        currency=item.currency,
        dataset_id_text=item.dataset_id,
        window_days_text=str(item.window_days),
        segment_text=item.segment,
        model_id_text=item.model_id,
        schema_version=str(item.schema_version),
        floor_value=format(item.floor_value, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_budget_audit_views(items: list[ScheduledBudgetAudit]) -> list[ScheduledBudgetAuditView]:
    views: list[ScheduledBudgetAuditView] = []
    for item in items:
        views.append(to_scheduled_budget_audit_view(item))
    return views


def sum_scheduled_budget_audit_view(view: ScheduledBudgetAuditView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_cost = float(view.cost_text)
    parsed_window_days = int(view.window_days_text)
    return float(parsed_attempts) + parsed_cost + float(parsed_window_days)


@dataclass
class ScheduledBudgetAuditWorkflow:
    """Moves scheduled budget audits through their life cycle and keeps a journal of what it did."""

    store: ScheduledBudgetAuditStore
    validator: ScheduledBudgetAuditValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledBudgetAuditEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled budget audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledBudgetAuditStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled budget audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledBudgetAuditStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled budget audit {code} not found")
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


def new_scheduled_budget_audit_workflow(
    store: ScheduledBudgetAuditStore,
    clock: Clock,
    flags: Registry,
) -> ScheduledBudgetAuditWorkflow:
    return ScheduledBudgetAuditWorkflow(
        store=store,
        validator=default_scheduled_budget_audit_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_budget_audit_engine(flags),
    )


def scheduled_budget_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def normalize_scheduled_budget_audit_code(code: str) -> str:
    """Puts a scheduled budget audit code in its canonical SBA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SBA-"):
        return clean
    return f"SBA-{clean.replace(' ', '-')}"
