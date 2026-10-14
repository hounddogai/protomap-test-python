"""Default parameter drafts: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultParameterDraftStatus(StrEnum):
    """Where a default parameter draft is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class DefaultParameterDraft:
    """The record of a default parameter draft and its current status."""

    code: str
    name: str
    job_id: str
    bytes_scanned: int
    weight: float
    status: DefaultParameterDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultParameterDraftStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: DefaultParameterDraftStatus) -> bool:
        match self.status:
            case DefaultParameterDraftStatus.DRAFT:
                return next_ == DefaultParameterDraftStatus.SUSPENDED
            case DefaultParameterDraftStatus.PENDING:
                match next_:
                    case DefaultParameterDraftStatus.CLOSED:
                        return True
                return False
            case DefaultParameterDraftStatus.ACTIVE:
                return next_ == DefaultParameterDraftStatus.SUSPENDED or next_ == DefaultParameterDraftStatus.CLOSED
            case DefaultParameterDraftStatus.SUSPENDED:
                match next_:
                    case DefaultParameterDraftStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultParameterDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default parameter draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def effective_value(self) -> float:
        return round(float(self.bytes_scanned) - self.weight, 2)

    def copy(self) -> DefaultParameterDraft:
        return DefaultParameterDraft(
            code=self.code,
            name=self.name,
            job_id=self.job_id,
            bytes_scanned=self.bytes_scanned,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_default_parameter_draft(code: str, name: str) -> DefaultParameterDraft:
    """Starts a default parameter draft in status draft."""
    return DefaultParameterDraft(
        code=code,
        name=name,
        job_id="",
        bytes_scanned=0,
        weight=0.0,
        status=DefaultParameterDraftStatus.DRAFT,
    )


class DefaultParameterDraftRule(Protocol):
    """A rule a default parameter draft must pass. Check returns its problems, or none."""

    def check(self, item: DefaultParameterDraft) -> list[str]: ...


@dataclass
class DefaultParameterDraftJobIdLengthRule:
    max_length: int

    def check(self, item: DefaultParameterDraft) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultParameterDraftRequiredNameRule:
    message: str

    def check(self, item: DefaultParameterDraft) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultParameterDraftAllowedNameRule:
    allowed: list[str]

    def check(self, item: DefaultParameterDraft) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is inconsistent"]
        return []


@dataclass
class DefaultParameterDraftNameLengthRule:
    max_length: int

    def check(self, item: DefaultParameterDraft) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultParameterDraftRequiredJobIdRule:
    message: str

    def check(self, item: DefaultParameterDraft) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultParameterDraftBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: DefaultParameterDraft) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class DefaultParameterDraftValidator:
    """Runs every rule of a default parameter draft."""

    rules: list[DefaultParameterDraftRule]

    def validate(self, item: DefaultParameterDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultParameterDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultParameterDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_parameter_draft_validator() -> DefaultParameterDraftValidator:
    return DefaultParameterDraftValidator(
        rules=[DefaultParameterDraftJobIdLengthRule(max_length=120), DefaultParameterDraftRequiredNameRule(message="default parameter draft needs this field"), DefaultParameterDraftAllowedNameRule(allowed=[]), DefaultParameterDraftNameLengthRule(max_length=3600), DefaultParameterDraftRequiredJobIdRule(message="default parameter draft needs a value"), DefaultParameterDraftBytesScannedRangeRule(min=16, max=120)],
    )


class DefaultParameterDraftStore(Protocol):
    """Keeps default parameter drafts by code."""

    def find(self, code: str) -> DefaultParameterDraft | None: ...

    def save(self, item: DefaultParameterDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultParameterDraft]: ...


@dataclass
class MemoryDefaultParameterDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultParameterDraft]
    order: list[str]

    def find(self, code: str) -> DefaultParameterDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultParameterDraft) -> None:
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

    def list(self) -> list[DefaultParameterDraft]:
        out: list[DefaultParameterDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_parameter_draft_store() -> DefaultParameterDraftStore:
    return MemoryDefaultParameterDraftStore(items={}, order=[])


@dataclass
class CachedDefaultParameterDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultParameterDraftStore
    entries: dict[str, DefaultParameterDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultParameterDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultParameterDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultParameterDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultParameterDraft]:
        return self.inner.list()


def new_cached_default_parameter_draft_store(
    inner: MemoryDefaultParameterDraftStore,
    ttl: int,
    clock: Clock,
) -> DefaultParameterDraftStore:
    return CachedDefaultParameterDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultParameterDraftQuery:
    """Selects default parameter drafts. Empty fields match all."""

    name: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultParameterDraft) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultParameterDraft]) -> list[DefaultParameterDraft]:
        matched: list[DefaultParameterDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_parameter_drafts(
    store: DefaultParameterDraftStore,
    query: DefaultParameterDraftQuery,
) -> list[DefaultParameterDraft]:
    return query.apply(store.list())


class DefaultParameterDraftModifier(Protocol):
    """One step of the default parameter draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultParameterDraft, value: float) -> float: ...


@dataclass
class CapDefaultParameterDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultParameterDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingDefaultParameterDraftAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultParameterDraft, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class NameDefaultParameterDraftAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: DefaultParameterDraft, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentDefaultParameterDraftAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultParameterDraft, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultParameterDraftBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: DefaultParameterDraft, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class DefaultParameterDraftEngine:
    """Runs the default parameter draft steps in order and keeps a trace of each."""

    steps: list[DefaultParameterDraftModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DefaultParameterDraft) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultParameterDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_default_parameter_draft_engine() -> DefaultParameterDraftEngine:
    return DefaultParameterDraftEngine(
        steps=[CapDefaultParameterDraftAdjuster(cap=21839.0), RoundingDefaultParameterDraftAdjuster(step=5.0), NameDefaultParameterDraftAdjuster(factors={"west": 1.25, "retail": 0.97}), PercentDefaultParameterDraftAdjuster(percent=-10.2), DefaultParameterDraftBytesScannedOffsetAdjuster(weight=1.02)],
        trace=[],
        floor=1.5,
        ceiling=23752.9,
    )


@dataclass
class DefaultParameterDraftView:
    """How screens and exports show a default parameter draft."""

    code: str
    name: str
    job_id: str
    bytes_scanned: str
    weight_text: str
    status_label: str


def to_default_parameter_draft_view(item: DefaultParameterDraft) -> DefaultParameterDraftView:
    return DefaultParameterDraftView(
        code=item.code,
        name=item.name,
        job_id=item.job_id,
        bytes_scanned=str(item.bytes_scanned),
        weight_text=format(item.weight, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_default_parameter_draft_views(items: list[DefaultParameterDraft]) -> list[DefaultParameterDraftView]:
    views: list[DefaultParameterDraftView] = []
    for item in items:
        views.append(to_default_parameter_draft_view(item))
    return views


def sum_default_parameter_draft_view(view: DefaultParameterDraftView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_weight = float(view.weight_text)
    return float(parsed_bytes_scanned) + parsed_weight


@dataclass
class DefaultParameterDraftReport:
    """Totals of default parameter drafts by name."""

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


def build_default_parameter_draft_report(
    title: str,
    items: list[DefaultParameterDraft],
    clock: Clock,
) -> DefaultParameterDraftReport:
    groups: dict[str, list[DefaultParameterDraft]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DefaultParameterDraft] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_value()), 2)
        counts[key] = len(members)
    return DefaultParameterDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DefaultParameterDraftWorkflow:
    """Moves default parameter drafts through their life cycle and keeps a journal of what it did."""

    store: DefaultParameterDraftStore
    validator: DefaultParameterDraftValidator
    clock: Clock
    journal: list[str]
    engine: DefaultParameterDraftEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default parameter draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultParameterDraftStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default parameter draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultParameterDraftStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default parameter draft {code} not found")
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


def new_default_parameter_draft_workflow(
    store: DefaultParameterDraftStore,
    clock: Clock,
) -> DefaultParameterDraftWorkflow:
    return DefaultParameterDraftWorkflow(
        store=store,
        validator=default_default_parameter_draft_validator(),
        clock=clock,
        journal=[],
        engine=default_default_parameter_draft_engine(),
    )


def default_parameter_draft_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def default_parameter_draft_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 15198.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 15198.0:
            break
        spent += amount
        accepted += 1
    return accepted


def default_parameter_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.22
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
