"""Parameter milestones: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.notebook.record_item.notebook_record import NotebookRecord, notebook_record_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ParameterMilestoneStatus(StrEnum):
    """Where a parameter milestone is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ParameterMilestone:
    """A parameter milestone. Its code is unique within a tenant."""

    code: str
    title: str
    phone: str
    source: str
    timezone: str
    batch_size: int
    description: str
    visible: bool
    sample_rate: float
    threshold: float
    status: ParameterMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ParameterMilestoneStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ParameterMilestoneStatus) -> bool:
        match self.status:
            case ParameterMilestoneStatus.DRAFT:
                match next_:
                    case ParameterMilestoneStatus.ACTIVE | ParameterMilestoneStatus.SUSPENDED:
                        return True
                return False
            case ParameterMilestoneStatus.PENDING:
                match next_:
                    case ParameterMilestoneStatus.CLOSED:
                        return True
                return False
            case ParameterMilestoneStatus.ACTIVE:
                return next_ == ParameterMilestoneStatus.CLOSED
            case ParameterMilestoneStatus.SUSPENDED:
                match next_:
                    case ParameterMilestoneStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ParameterMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"parameter milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def adjusted_load(self) -> float:
        return round(self.sample_rate - float(self.batch_size), 2)

    def copy(self) -> ParameterMilestone:
        return ParameterMilestone(
            code=self.code,
            title=self.title,
            phone=self.phone,
            source=self.source,
            timezone=self.timezone,
            batch_size=self.batch_size,
            description=self.description,
            visible=self.visible,
            sample_rate=self.sample_rate,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_parameter_milestone(code: str, title: str) -> ParameterMilestone:
    """Starts a parameter milestone in status draft."""
    return ParameterMilestone(
        code=code,
        title=title,
        phone="",
        source="",
        timezone="",
        batch_size=0,
        description="",
        visible=False,
        sample_rate=0.0,
        threshold=0.0,
        status=ParameterMilestoneStatus.DRAFT,
    )


class ParameterMilestoneRule(Protocol):
    """A rule a parameter milestone must pass. Check returns its problems, or none."""

    def check(self, item: ParameterMilestone) -> list[str]: ...


@dataclass
class ParameterMilestoneBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: ParameterMilestone) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ParameterMilestoneCodePrefixRule:
    prefix: str

    def check(self, item: ParameterMilestone) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ParameterMilestoneAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ParameterMilestone) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class ParameterMilestoneValidator:
    """Runs every rule of a parameter milestone."""

    rules: list[ParameterMilestoneRule]

    def validate(self, item: ParameterMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ParameterMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ParameterMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_parameter_milestone_validator() -> ParameterMilestoneValidator:
    return ParameterMilestoneValidator(
        rules=[ParameterMilestoneBatchSizeRangeRule(min=86400, max=86400), ParameterMilestoneCodePrefixRule(prefix="OPS"), ParameterMilestoneAllowedCodeRule(allowed=["pending", "tiered"])],
    )


class ParameterMilestoneStore(Protocol):
    """Keeps parameter milestones by code."""

    def find(self, code: str) -> ParameterMilestone | None: ...

    def save(self, item: ParameterMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ParameterMilestone]: ...


@dataclass
class MemoryParameterMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ParameterMilestone]
    order: list[str]

    def find(self, code: str) -> ParameterMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ParameterMilestone) -> None:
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

    def list(self) -> list[ParameterMilestone]:
        out: list[ParameterMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_parameter_milestone_store() -> ParameterMilestoneStore:
    return MemoryParameterMilestoneStore(items={}, order=[])


@dataclass
class CachedParameterMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryParameterMilestoneStore
    entries: dict[str, ParameterMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ParameterMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ParameterMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ParameterMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ParameterMilestone]:
        return self.inner.list()


def new_cached_parameter_milestone_store(
    inner: MemoryParameterMilestoneStore,
    ttl: int,
    clock: Clock,
) -> ParameterMilestoneStore:
    return CachedParameterMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ParameterMilestoneQuery:
    """Selects parameter milestones. Empty fields match all."""

    source: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: ParameterMilestone) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ParameterMilestone]) -> list[ParameterMilestone]:
        matched: list[ParameterMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_parameter_milestones(
    store: ParameterMilestoneStore,
    query: ParameterMilestoneQuery,
) -> list[ParameterMilestone]:
    return query.apply(store.list())


class ParameterMilestoneFactor(Protocol):
    """One step of the parameter milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ParameterMilestone, value: float) -> float: ...


@dataclass
class SourceParameterMilestoneAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: ParameterMilestone, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ParameterMilestoneThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: ParameterMilestone, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class RoundingParameterMilestoneAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ParameterMilestone, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapParameterMilestoneAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ParameterMilestone, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentParameterMilestoneAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ParameterMilestone, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumParameterMilestoneAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ParameterMilestone, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ParameterMilestoneEngine:
    """Runs the parameter milestone steps in order and keeps a trace of each."""

    steps: list[ParameterMilestoneFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ParameterMilestone) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ParameterMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_parameter_milestone_engine() -> ParameterMilestoneEngine:
    return ParameterMilestoneEngine(
        steps=[SourceParameterMilestoneAdjuster(factors={"north": 0.92}), ParameterMilestoneThresholdOffsetAdjuster(weight=1.9), RoundingParameterMilestoneAdjuster(step=0.1), CapParameterMilestoneAdjuster(cap=43563.0), PercentParameterMilestoneAdjuster(percent=-24.3), MinimumParameterMilestoneAdjuster(minimum=15.6)],
        trace=[],
        floor=3.4,
        ceiling=34681.6,
    )


@dataclass
class ParameterMilestoneView:
    """How screens and exports show a parameter milestone."""

    code: str
    title: str
    phone: str
    source: str
    timezone: str
    batch_size: str
    description_text: str
    visible_text: str
    sample_rate: str
    threshold: str
    status_label: str


def to_parameter_milestone_view(item: ParameterMilestone) -> ParameterMilestoneView:
    return ParameterMilestoneView(
        code=item.code,
        title=item.title,
        phone=item.phone,
        source=item.source,
        timezone=item.timezone,
        batch_size=str(item.batch_size),
        description_text=truncate(item.description, 80),
        visible_text=f"{item.visible}",
        sample_rate=format(item.sample_rate, ".2f"),
        threshold=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_parameter_milestone_views(items: list[ParameterMilestone]) -> list[ParameterMilestoneView]:
    views: list[ParameterMilestoneView] = []
    for item in items:
        views.append(to_parameter_milestone_view(item))
    return views


def sum_parameter_milestone_view(view: ParameterMilestoneView) -> float:
    parsed_batch_size = int(view.batch_size)
    parsed_sample_rate = float(view.sample_rate)
    parsed_threshold = float(view.threshold)
    return float(parsed_batch_size) + parsed_sample_rate + parsed_threshold


@dataclass
class ParameterMilestoneReport:
    """Totals of parameter milestones by source."""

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


def build_parameter_milestone_report(
    title: str,
    items: list[ParameterMilestone],
    clock: Clock,
) -> ParameterMilestoneReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_load()
        counts[key] = counts.get(key, 0) + 1
    return ParameterMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ParameterMilestoneService:
    """Moves parameter milestones through their life cycle and keeps a journal of what it did."""

    store: ParameterMilestoneStore
    validator: ParameterMilestoneValidator
    clock: Clock
    journal: list[str]
    engine: ParameterMilestoneEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"parameter milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(ParameterMilestoneStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"parameter milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ParameterMilestoneStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"parameter milestone {code} not found")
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


def new_parameter_milestone_service(store: ParameterMilestoneStore, clock: Clock) -> ParameterMilestoneService:
    return ParameterMilestoneService(
        store=store,
        validator=default_parameter_milestone_validator(),
        clock=clock,
        journal=[],
        engine=default_parameter_milestone_engine(),
    )


def parameter_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 36786.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 36786.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_parameter_milestone(score: float) -> str:
    """Names the band a parameter milestone score falls in."""
    if score < 40.5:
        return "critical"
    if score < 98.5:
        return "ok"
    return "elevated"


def parameter_milestone_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def summarize_notebook_records_for_milestone(items: list[NotebookRecord]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_parameter_milestones_from_record(items: list[NotebookRecord]) -> list[ParameterMilestone]:
    out: list[ParameterMilestone] = []
    for item in items:
        derived = new_parameter_milestone(item.code + "-draft", item.label())
        out.append(derived)
    return out


def resolve_parameter_milestone(item: ParameterMilestone) -> str:
    return notebook_record_bucket(item.adjusted_load())
