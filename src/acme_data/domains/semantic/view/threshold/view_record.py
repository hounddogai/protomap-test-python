"""View records: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.join_path.override_item.join_path_override import (
    JoinPathOverride,
    normalize_join_path_override_code,
)
from acme_data.domains.semantic.view.budget.fallback_view_budget import (
    FallbackViewBudget,
    fallback_view_budget_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ViewRecordStatus(StrEnum):
    """Where a view record is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ViewRecord:
    """One view record, with what the planners need to act on it."""

    code: str
    label: str
    channel: str
    external_ref: str
    capacity: int
    description: str
    status: ViewRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ViewRecordStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ViewRecordStatus) -> bool:
        match self.status:
            case ViewRecordStatus.CREATED:
                return next_ == ViewRecordStatus.VALIDATED or next_ == ViewRecordStatus.PUBLISHED
            case ViewRecordStatus.VALIDATED:
                match next_:
                    case ViewRecordStatus.PUBLISHED | ViewRecordStatus.RETIRED:
                        return True
                return False
            case ViewRecordStatus.PUBLISHED:
                match next_:
                    case ViewRecordStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ViewRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"view record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'view record'} {self.code}"

    def measured_value(self) -> float:
        return float(self.capacity)

    def copy(self) -> ViewRecord:
        return ViewRecord(
            code=self.code,
            label=self.label,
            channel=self.channel,
            external_ref=self.external_ref,
            capacity=self.capacity,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_view_record(code: str, label: str) -> ViewRecord:
    """Starts a view record in status created."""
    return ViewRecord(
        code=code,
        label=label,
        channel="",
        external_ref="",
        capacity=0,
        description="",
        status=ViewRecordStatus.CREATED,
    )


class ViewRecordRule(Protocol):
    """A rule a view record must pass. Check returns its problems, or none."""

    def check(self, item: ViewRecord) -> list[str]: ...


@dataclass
class ViewRecordExternalRefLengthRule:
    max_length: int

    def check(self, item: ViewRecord) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ViewRecordRequiredLabelRule:
    message: str

    def check(self, item: ViewRecord) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ViewRecordRequiredChannelRule:
    message: str

    def check(self, item: ViewRecord) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class ViewRecordLabelLengthRule:
    max_length: int

    def check(self, item: ViewRecord) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ViewRecordValidator:
    """Runs every rule of a view record."""

    rules: list[ViewRecordRule]

    def validate(self, item: ViewRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ViewRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ViewRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_view_record_validator() -> ViewRecordValidator:
    return ViewRecordValidator(
        rules=[ViewRecordExternalRefLengthRule(max_length=1000), ViewRecordRequiredLabelRule(message="view record needs a value"), ViewRecordRequiredChannelRule(message="view record needs a value"), ViewRecordLabelLengthRule(max_length=3600)],
    )


class ViewRecordStore(Protocol):
    """Keeps view records by code."""

    def find(self, code: str) -> ViewRecord | None: ...

    def save(self, item: ViewRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ViewRecord]: ...


@dataclass
class MemoryViewRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ViewRecord]
    order: list[str]

    def find(self, code: str) -> ViewRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ViewRecord) -> None:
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

    def list(self) -> list[ViewRecord]:
        out: list[ViewRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_view_record_store() -> ViewRecordStore:
    return MemoryViewRecordStore(items={}, order=[])


@dataclass
class CachedViewRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryViewRecordStore
    entries: dict[str, ViewRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ViewRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ViewRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ViewRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ViewRecord]:
        return self.inner.list()


def new_cached_view_record_store(inner: MemoryViewRecordStore, ttl: int, clock: Clock) -> ViewRecordStore:
    return CachedViewRecordStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ViewRecordQuery:
    """Selects view records. Empty fields match all."""

    channel: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ViewRecord) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ViewRecord]) -> list[ViewRecord]:
        matched: list[ViewRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_view_records(store: ViewRecordStore, query: ViewRecordQuery) -> list[ViewRecord]:
    return query.apply(store.list())


class ViewRecordModifier(Protocol):
    """One step of the view record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ViewRecord, value: float) -> float: ...


@dataclass
class FlaggedViewRecordAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ViewRecord, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentViewRecordAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ViewRecord, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumViewRecordAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ViewRecord, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapViewRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ViewRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ViewRecordEngine:
    """Runs the view record steps in order and keeps a trace of each."""

    steps: list[ViewRecordModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ViewRecord) -> float:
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

    def evaluate_all(self, items: list[ViewRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_view_record_engine(flags: Registry) -> ViewRecordEngine:
    return ViewRecordEngine(
        steps=[FlaggedViewRecordAdjuster(flags=flags, flag="view-record-strict", percent=-6.0), PercentViewRecordAdjuster(percent=-11.2), MinimumViewRecordAdjuster(minimum=41.3), CapViewRecordAdjuster(cap=46426.0)],
        trace=[],
        floor=4.8,
        ceiling=11786.7,
    )


@dataclass
class ViewRecordView:
    """How screens and exports show a view record."""

    code: str
    label: str
    channel: str
    external_ref: str
    capacity: str
    description: str
    status_label: str


def to_view_record_view(item: ViewRecord) -> ViewRecordView:
    return ViewRecordView(
        code=item.code,
        label=item.label,
        channel=truncate(item.channel, 80),
        external_ref=item.external_ref,
        capacity=str(item.capacity),
        description=item.description,
        status_label=f"{item.status}".upper(),
    )


def to_view_record_views(items: list[ViewRecord]) -> list[ViewRecordView]:
    views: list[ViewRecordView] = []
    for item in items:
        views.append(to_view_record_view(item))
    return views


def sum_view_record_view(view: ViewRecordView) -> float:
    parsed_capacity = int(view.capacity)
    return float(parsed_capacity)


@dataclass
class ViewRecordReport:
    """Totals of view records by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_view_record_report(title: str, items: list[ViewRecord], clock: Clock) -> ViewRecordReport:
    groups: dict[str, list[ViewRecord]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ViewRecord] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return ViewRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ViewRecordService:
    """Moves view records through their life cycle and keeps a journal of what it did."""

    store: ViewRecordStore
    validator: ViewRecordValidator
    clock: Clock
    journal: list[str]
    engine: ViewRecordEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"view record {code} not found")
        self.validator.require_valid(item)
        item.move_to(ViewRecordStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"view record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ViewRecordStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"view record {code} not found")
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


def new_view_record_service(store: ViewRecordStore, clock: Clock, flags: Registry) -> ViewRecordService:
    return ViewRecordService(
        store=store,
        validator=default_view_record_validator(),
        clock=clock,
        journal=[],
        engine=default_view_record_engine(flags),
    )


def probe_view_record() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("view-record")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def view_record_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 49718.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 49718.0:
            break
        spent += amount
        accepted += 1
    return accepted


def view_record_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.4
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_view_record_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_fallback_view_budgets_for_record(items: list[FallbackViewBudget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_view_records_from_budget(items: list[FallbackViewBudget]) -> list[ViewRecord]:
    out: list[ViewRecord] = []
    for item in items:
        derived = new_view_record(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def resolve_view_record(item: ViewRecord) -> str:
    return fallback_view_budget_bucket(item.measured_value())


def summarize_join_path_overrides_for_record(items: list[JoinPathOverride]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_view_records_from_override(items: list[JoinPathOverride]) -> list[ViewRecord]:
    out: list[ViewRecord] = []
    for item in items:
        derived = new_view_record(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def plan_view_record(item: ViewRecord) -> str:
    return normalize_join_path_override_code(item.code)
