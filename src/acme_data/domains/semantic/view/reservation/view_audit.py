"""View audits: the record, its validation rules, stores, calculation, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ViewAuditStatus(StrEnum):
    """Where a view audit is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ViewAudit:
    """A view audit as the view team keeps it."""

    code: str
    name: str
    quantity: int
    revision: int
    partition: str
    rate: float
    unit: str
    status: ViewAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ViewAuditStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ViewAuditStatus) -> bool:
        match self.status:
            case ViewAuditStatus.PLANNED:
                return next_ == ViewAuditStatus.SCHEDULED
            case ViewAuditStatus.SCHEDULED:
                match next_:
                    case ViewAuditStatus.COMPLETED:
                        return True
                return False
            case ViewAuditStatus.IN_PROGRESS:
                return next_ == ViewAuditStatus.COMPLETED
            case ViewAuditStatus.COMPLETED:
                return next_ == ViewAuditStatus.CANCELLED
        return False

    def move_to(self, next_: ViewAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"view audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def weighted_exposure(self) -> float:
        return round(float(self.quantity) + float(self.revision), 2)

    def copy(self) -> ViewAudit:
        return ViewAudit(
            code=self.code,
            name=self.name,
            quantity=self.quantity,
            revision=self.revision,
            partition=self.partition,
            rate=self.rate,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_view_audit(code: str, name: str) -> ViewAudit:
    """Starts a view audit in status planned."""
    return ViewAudit(
        code=code,
        name=name,
        quantity=0,
        revision=0,
        partition="",
        rate=0.0,
        unit="",
        status=ViewAuditStatus.PLANNED,
    )


class ViewAuditRule(Protocol):
    """A rule a view audit must pass. Check returns its problems, or none."""

    def check(self, item: ViewAudit) -> list[str]: ...


@dataclass
class ViewAuditCodePrefixRule:
    prefix: str

    def check(self, item: ViewAudit) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ViewAuditQuantityRangeRule:
    min: int
    max: int

    def check(self, item: ViewAudit) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class ViewAuditRequiredNameRule:
    message: str

    def check(self, item: ViewAudit) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ViewAuditRevisionRangeRule:
    min: int
    max: int

    def check(self, item: ViewAudit) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ViewAuditNameLengthRule:
    max_length: int

    def check(self, item: ViewAudit) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ViewAuditPartitionLengthRule:
    max_length: int

    def check(self, item: ViewAudit) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ViewAuditValidator:
    """Runs every rule of a view audit."""

    rules: list[ViewAuditRule]

    def validate(self, item: ViewAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ViewAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ViewAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_view_audit_validator() -> ViewAuditValidator:
    return ViewAuditValidator(
        rules=[ViewAuditCodePrefixRule(prefix="X"), ViewAuditQuantityRangeRule(min=32, max=80), ViewAuditRequiredNameRule(message="view audit needs this field"), ViewAuditRevisionRangeRule(min=16, max=120), ViewAuditNameLengthRule(max_length=64), ViewAuditPartitionLengthRule(max_length=64)],
    )


class ViewAuditStore(Protocol):
    """Keeps view audits by code."""

    def find(self, code: str) -> ViewAudit | None: ...

    def save(self, item: ViewAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ViewAudit]: ...


@dataclass
class MemoryViewAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ViewAudit]
    order: list[str]

    def find(self, code: str) -> ViewAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ViewAudit) -> None:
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

    def list(self) -> list[ViewAudit]:
        out: list[ViewAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_view_audit_store() -> ViewAuditStore:
    return MemoryViewAuditStore(items={}, order=[])


@dataclass
class CachedViewAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryViewAuditStore
    entries: dict[str, ViewAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ViewAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ViewAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ViewAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ViewAudit]:
        return self.inner.list()


def new_cached_view_audit_store(inner: MemoryViewAuditStore, ttl: int, clock: Clock) -> ViewAuditStore:
    return CachedViewAuditStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ViewAuditQuery:
    """Selects view audits. Empty fields match all."""

    unit: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: ViewAudit) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ViewAudit]) -> list[ViewAudit]:
        matched: list[ViewAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_view_audits(store: ViewAuditStore, query: ViewAuditQuery) -> list[ViewAudit]:
    return query.apply(store.list())


class ViewAuditAdjuster(Protocol):
    """One step of the view audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ViewAudit, value: float) -> float: ...


@dataclass
class ViewAuditRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: ViewAudit, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class TieredViewAuditAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ViewAudit, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingViewAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ViewAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumViewAuditAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ViewAudit, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapViewAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ViewAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ViewAuditEngine:
    """Runs the view audit steps in order and keeps a trace of each."""

    steps: list[ViewAuditAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ViewAudit) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ViewAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_view_audit_engine() -> ViewAuditEngine:
    return ViewAuditEngine(
        steps=[ViewAuditRateOffsetAdjuster(weight=0.23), TieredViewAuditAdjuster(bounds=[423.0, 6422.0, 6981.0, 8534.0], rates=[1.03, 1.17, 0.93, 1.07]), RoundingViewAuditAdjuster(step=1.0), MinimumViewAuditAdjuster(minimum=15.6), CapViewAuditAdjuster(cap=14104.0)],
        trace=[],
        floor=4.1,
        ceiling=25234.4,
    )


@dataclass
class ViewAuditView:
    """How screens and exports show a view audit."""

    code: str
    name_text: str
    quantity: str
    revision: str
    partition_text: str
    rate_text: str
    unit_text: str
    status_label: str


def to_view_audit_view(item: ViewAudit) -> ViewAuditView:
    return ViewAuditView(
        code=truncate(item.code, 80),
        name_text=item.name,
        quantity=str(item.quantity),
        revision=str(item.revision),
        partition_text=item.partition,
        rate_text=format(item.rate, ".2f"),
        unit_text=item.unit,
        status_label=f"{item.status}".upper(),
    )


def to_view_audit_views(items: list[ViewAudit]) -> list[ViewAuditView]:
    views: list[ViewAuditView] = []
    for item in items:
        views.append(to_view_audit_view(item))
    return views


def sum_view_audit_view(view: ViewAuditView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_revision = int(view.revision)
    parsed_rate = float(view.rate_text)
    return float(parsed_quantity) + float(parsed_revision) + parsed_rate


@dataclass
class ViewAuditReport:
    """Totals of view audits by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_view_audit_report(title: str, items: list[ViewAudit], clock: Clock) -> ViewAuditReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return ViewAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ViewAuditWorkflow:
    """Moves view audits through their life cycle and keeps a journal of what it did."""

    store: ViewAuditStore
    validator: ViewAuditValidator
    clock: Clock
    journal: list[str]
    engine: ViewAuditEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"view audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(ViewAuditStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"view audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ViewAuditStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"view audit {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_view_audit_workflow(store: ViewAuditStore, clock: Clock) -> ViewAuditWorkflow:
    return ViewAuditWorkflow(
        store=store,
        validator=default_view_audit_validator(),
        clock=clock,
        journal=[],
        engine=default_view_audit_engine(),
    )


def merge_view_audit_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_view_audit(score: float) -> str:
    """Names the band a view audit score falls in."""
    if score < 53.5:
        return "elevated"
    if score < 61.8:
        return "low"
    return "ok"
