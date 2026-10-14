"""Parameter baselines: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ParameterBaselineStatus(StrEnum):
    """Where a parameter baseline is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ParameterBaseline:
    """The record of a parameter baseline and its current status."""

    code: str
    label: str
    unit: str
    sample_rate: float
    weight: float
    sequence: int
    status: ParameterBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ParameterBaselineStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ParameterBaselineStatus) -> bool:
        match self.status:
            case ParameterBaselineStatus.DRAFT:
                match next_:
                    case ParameterBaselineStatus.ACTIVE:
                        return True
                return False
            case ParameterBaselineStatus.PENDING:
                match next_:
                    case ParameterBaselineStatus.SUSPENDED | ParameterBaselineStatus.CLOSED:
                        return True
                return False
            case ParameterBaselineStatus.ACTIVE:
                return next_ == ParameterBaselineStatus.SUSPENDED or next_ == ParameterBaselineStatus.CLOSED
            case ParameterBaselineStatus.SUSPENDED:
                match next_:
                    case ParameterBaselineStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ParameterBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"parameter baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'parameter baseline'} {self.code}"

    def net_value(self) -> float:
        return round(self.sample_rate + float(self.sequence), 2)

    def copy(self) -> ParameterBaseline:
        return ParameterBaseline(
            code=self.code,
            label=self.label,
            unit=self.unit,
            sample_rate=self.sample_rate,
            weight=self.weight,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_parameter_baseline(code: str, label: str) -> ParameterBaseline:
    """Starts a parameter baseline in status draft."""
    return ParameterBaseline(
        code=code,
        label=label,
        unit="",
        sample_rate=0.0,
        weight=0.0,
        sequence=0,
        status=ParameterBaselineStatus.DRAFT,
    )


class ParameterBaselineRule(Protocol):
    """A rule a parameter baseline must pass. Check returns its problems, or none."""

    def check(self, item: ParameterBaseline) -> list[str]: ...


@dataclass
class ParameterBaselineRequiredCodeRule:
    message: str

    def check(self, item: ParameterBaseline) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ParameterBaselineSequenceRangeRule:
    min: int
    max: int

    def check(self, item: ParameterBaseline) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class ParameterBaselineCodePrefixRule:
    prefix: str

    def check(self, item: ParameterBaseline) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ParameterBaselineCodeLengthRule:
    max_length: int

    def check(self, item: ParameterBaseline) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ParameterBaselineRequiredLabelRule:
    message: str

    def check(self, item: ParameterBaseline) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ParameterBaselineValidator:
    """Runs every rule of a parameter baseline."""

    rules: list[ParameterBaselineRule]

    def validate(self, item: ParameterBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ParameterBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ParameterBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_parameter_baseline_validator() -> ParameterBaselineValidator:
    return ParameterBaselineValidator(
        rules=[ParameterBaselineRequiredCodeRule(message="parameter baseline needs a value"), ParameterBaselineSequenceRangeRule(min=80, max=86400), ParameterBaselineCodePrefixRule(prefix="OPS"), ParameterBaselineCodeLengthRule(max_length=16), ParameterBaselineRequiredLabelRule(message="parameter baseline needs an entry")],
    )


class ParameterBaselineStore(Protocol):
    """Keeps parameter baselines by code."""

    def find(self, code: str) -> ParameterBaseline | None: ...

    def save(self, item: ParameterBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ParameterBaseline]: ...


@dataclass
class MemoryParameterBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ParameterBaseline]
    order: list[str]

    def find(self, code: str) -> ParameterBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ParameterBaseline) -> None:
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

    def list(self) -> list[ParameterBaseline]:
        out: list[ParameterBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_parameter_baseline_store() -> ParameterBaselineStore:
    return MemoryParameterBaselineStore(items={}, order=[])


@dataclass
class CachedParameterBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryParameterBaselineStore
    entries: dict[str, ParameterBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ParameterBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ParameterBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ParameterBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ParameterBaseline]:
        return self.inner.list()


def new_cached_parameter_baseline_store(
    inner: MemoryParameterBaselineStore,
    ttl: int,
    clock: Clock,
) -> ParameterBaselineStore:
    return CachedParameterBaselineStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ParameterBaselineQuery:
    """Selects parameter baselines. Empty fields match all."""

    unit: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: ParameterBaseline) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ParameterBaseline]) -> list[ParameterBaseline]:
        matched: list[ParameterBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_parameter_baselines(
    store: ParameterBaselineStore,
    query: ParameterBaselineQuery,
) -> list[ParameterBaseline]:
    return query.apply(store.list())


@dataclass
class ParameterBaselineView:
    """How screens and exports show a parameter baseline."""

    code: str
    label: str
    unit_text: str
    sample_rate_text: str
    weight_text: str
    sequence: str
    status_label: str


def to_parameter_baseline_view(item: ParameterBaseline) -> ParameterBaselineView:
    return ParameterBaselineView(
        code=item.code,
        label=truncate(item.label, 80),
        unit_text=item.unit,
        sample_rate_text=format(item.sample_rate, ".2f"),
        weight_text=format(item.weight, ".2f"),
        sequence=str(item.sequence),
        status_label=f"{item.status}".upper(),
    )


def to_parameter_baseline_views(items: list[ParameterBaseline]) -> list[ParameterBaselineView]:
    views: list[ParameterBaselineView] = []
    for item in items:
        views.append(to_parameter_baseline_view(item))
    return views


def sum_parameter_baseline_view(view: ParameterBaselineView) -> float:
    parsed_sample_rate = float(view.sample_rate_text)
    parsed_weight = float(view.weight_text)
    parsed_sequence = int(view.sequence)
    return parsed_sample_rate + parsed_weight + float(parsed_sequence)


@dataclass
class ParameterBaselineReport:
    """Totals of parameter baselines by unit."""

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


def build_parameter_baseline_report(
    title: str,
    items: list[ParameterBaseline],
    clock: Clock,
) -> ParameterBaselineReport:
    groups: dict[str, list[ParameterBaseline]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ParameterBaseline] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_value()), 2)
        counts[key] = len(members)
    return ParameterBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ParameterBaselineWorkflow:
    """Moves parameter baselines through their life cycle and keeps a journal of what it did."""

    store: ParameterBaselineStore
    validator: ParameterBaselineValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"parameter baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(ParameterBaselineStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"parameter baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ParameterBaselineStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_parameter_baseline_workflow(store: ParameterBaselineStore, clock: Clock) -> ParameterBaselineWorkflow:
    return ParameterBaselineWorkflow(
        store=store,
        validator=default_parameter_baseline_validator(),
        clock=clock,
        journal=[],
    )


def normalize_parameter_baseline_code(code: str) -> str:
    """Puts a parameter baseline code in its canonical PB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PB-"):
        return clean
    return f"PB-{clean.replace(' ', '-')}"


def classify_parameter_baseline(score: float) -> str:
    """Names the band a parameter baseline score falls in."""
    if score < 7.1:
        return "medium"
    if score < 63.4:
        return "high"
    return "minimal"


def parameter_baseline_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.14
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def parameter_baseline_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
