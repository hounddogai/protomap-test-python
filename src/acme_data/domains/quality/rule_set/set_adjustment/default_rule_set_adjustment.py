"""Default rule set adjustments: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultRuleSetAdjustmentStatus(StrEnum):
    """Where a default rule set adjustment is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class DefaultRuleSetAdjustment:
    """A default rule set adjustment as the rule set team keeps it."""

    code: str
    name: str
    bytes_scanned: int
    sequence: int
    feature_name: str
    notes: str
    model_id: str
    created_at: int
    status: DefaultRuleSetAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultRuleSetAdjustmentStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: DefaultRuleSetAdjustmentStatus) -> bool:
        match self.status:
            case DefaultRuleSetAdjustmentStatus.PROPOSED:
                match next_:
                    case DefaultRuleSetAdjustmentStatus.REJECTED | DefaultRuleSetAdjustmentStatus.WITHDRAWN:
                        return True
                return False
            case DefaultRuleSetAdjustmentStatus.APPROVED:
                match next_:
                    case DefaultRuleSetAdjustmentStatus.REJECTED:
                        return True
                return False
            case DefaultRuleSetAdjustmentStatus.REJECTED:
                match next_:
                    case DefaultRuleSetAdjustmentStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultRuleSetAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default rule set adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def effective_total(self) -> float:
        return round(float(self.created_at) + float(self.sequence), 2)

    def copy(self) -> DefaultRuleSetAdjustment:
        return DefaultRuleSetAdjustment(
            code=self.code,
            name=self.name,
            bytes_scanned=self.bytes_scanned,
            sequence=self.sequence,
            feature_name=self.feature_name,
            notes=self.notes,
            model_id=self.model_id,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_default_rule_set_adjustment(code: str, name: str) -> DefaultRuleSetAdjustment:
    """Starts a default rule set adjustment in status proposed."""
    return DefaultRuleSetAdjustment(
        code=code,
        name=name,
        bytes_scanned=0,
        sequence=0,
        feature_name="",
        notes="",
        model_id="",
        created_at=0,
        status=DefaultRuleSetAdjustmentStatus.PROPOSED,
    )


class DefaultRuleSetAdjustmentRule(Protocol):
    """A rule a default rule set adjustment must pass. Check returns its problems, or none."""

    def check(self, item: DefaultRuleSetAdjustment) -> list[str]: ...


@dataclass
class DefaultRuleSetAdjustmentRequiredNotesRule:
    message: str

    def check(self, item: DefaultRuleSetAdjustment) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultRuleSetAdjustmentFeatureNameLengthRule:
    max_length: int

    def check(self, item: DefaultRuleSetAdjustment) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultRuleSetAdjustmentBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: DefaultRuleSetAdjustment) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class DefaultRuleSetAdjustmentRequiredNameRule:
    message: str

    def check(self, item: DefaultRuleSetAdjustment) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultRuleSetAdjustmentValidator:
    """Runs every rule of a default rule set adjustment."""

    rules: list[DefaultRuleSetAdjustmentRule]

    def validate(self, item: DefaultRuleSetAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultRuleSetAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultRuleSetAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_rule_set_adjustment_validator() -> DefaultRuleSetAdjustmentValidator:
    return DefaultRuleSetAdjustmentValidator(
        rules=[DefaultRuleSetAdjustmentRequiredNotesRule(message="default rule set adjustment needs a value"), DefaultRuleSetAdjustmentFeatureNameLengthRule(max_length=255), DefaultRuleSetAdjustmentBytesScannedRangeRule(min=32, max=1000), DefaultRuleSetAdjustmentRequiredNameRule(message="default rule set adjustment needs a value")],
    )


class DefaultRuleSetAdjustmentStore(Protocol):
    """Keeps default rule set adjustments by code."""

    def find(self, code: str) -> DefaultRuleSetAdjustment | None: ...

    def save(self, item: DefaultRuleSetAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultRuleSetAdjustment]: ...


@dataclass
class MemoryDefaultRuleSetAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultRuleSetAdjustment]
    order: list[str]

    def find(self, code: str) -> DefaultRuleSetAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultRuleSetAdjustment) -> None:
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

    def list(self) -> list[DefaultRuleSetAdjustment]:
        out: list[DefaultRuleSetAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_rule_set_adjustment_store() -> DefaultRuleSetAdjustmentStore:
    return MemoryDefaultRuleSetAdjustmentStore(items={}, order=[])


@dataclass
class CachedDefaultRuleSetAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultRuleSetAdjustmentStore
    entries: dict[str, DefaultRuleSetAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultRuleSetAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultRuleSetAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultRuleSetAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultRuleSetAdjustment]:
        return self.inner.list()


def new_cached_default_rule_set_adjustment_store(
    inner: MemoryDefaultRuleSetAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> DefaultRuleSetAdjustmentStore:
    return CachedDefaultRuleSetAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultRuleSetAdjustmentQuery:
    """Selects default rule set adjustments. Empty fields match all."""

    name: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultRuleSetAdjustment) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultRuleSetAdjustment]) -> list[DefaultRuleSetAdjustment]:
        matched: list[DefaultRuleSetAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_rule_set_adjustments(
    store: DefaultRuleSetAdjustmentStore,
    query: DefaultRuleSetAdjustmentQuery,
) -> list[DefaultRuleSetAdjustment]:
    return query.apply(store.list())


class DefaultRuleSetAdjustmentAdjuster(Protocol):
    """One step of the default rule set adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultRuleSetAdjustment, value: float) -> float: ...


@dataclass
class NameDefaultRuleSetAdjustmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: DefaultRuleSetAdjustment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentDefaultRuleSetAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultRuleSetAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapDefaultRuleSetAdjustmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultRuleSetAdjustment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingDefaultRuleSetAdjustmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultRuleSetAdjustment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DefaultRuleSetAdjustmentEngine:
    """Runs the default rule set adjustment steps in order and keeps a trace of each."""

    steps: list[DefaultRuleSetAdjustmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DefaultRuleSetAdjustment) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultRuleSetAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_default_rule_set_adjustment_engine() -> DefaultRuleSetAdjustmentEngine:
    return DefaultRuleSetAdjustmentEngine(
        steps=[NameDefaultRuleSetAdjustmentAdjuster(factors={"central": 1.36, "west": 1.27}), PercentDefaultRuleSetAdjustmentAdjuster(percent=20.2), CapDefaultRuleSetAdjustmentAdjuster(cap=17763.0), RoundingDefaultRuleSetAdjustmentAdjuster(step=5.0)],
        trace=[],
        floor=0.3,
        ceiling=50114.7,
    )


@dataclass
class DefaultRuleSetAdjustmentView:
    """How screens and exports show a default rule set adjustment."""

    code: str
    name_text: str
    bytes_scanned: str
    sequence: str
    feature_name: str
    notes: str
    model_id_text: str
    created_at: str
    status_label: str


def to_default_rule_set_adjustment_view(item: DefaultRuleSetAdjustment) -> DefaultRuleSetAdjustmentView:
    return DefaultRuleSetAdjustmentView(
        code=item.code,
        name_text=truncate(item.name, 80),
        bytes_scanned=str(item.bytes_scanned),
        sequence=str(item.sequence),
        feature_name=item.feature_name,
        notes=truncate(item.notes, 120),
        model_id_text=truncate(item.model_id, 40),
        created_at=str(item.created_at),
        status_label=f"{item.status}".upper(),
    )


def to_default_rule_set_adjustment_views(
    items: list[DefaultRuleSetAdjustment],
) -> list[DefaultRuleSetAdjustmentView]:
    views: list[DefaultRuleSetAdjustmentView] = []
    for item in items:
        views.append(to_default_rule_set_adjustment_view(item))
    return views


def sum_default_rule_set_adjustment_view(view: DefaultRuleSetAdjustmentView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_sequence = int(view.sequence)
    parsed_created_at = int(view.created_at)
    return float(parsed_bytes_scanned) + float(parsed_sequence) + float(parsed_created_at)


@dataclass
class DefaultRuleSetAdjustmentReport:
    """Totals of default rule set adjustments by name."""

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


def build_default_rule_set_adjustment_report(
    title: str,
    items: list[DefaultRuleSetAdjustment],
    clock: Clock,
) -> DefaultRuleSetAdjustmentReport:
    groups: dict[str, list[DefaultRuleSetAdjustment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DefaultRuleSetAdjustment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return DefaultRuleSetAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_default_rule_set_adjustment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def default_rule_set_adjustment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.09
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def default_rule_set_adjustment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 53984.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 53984.0:
            break
        spent += amount
        accepted += 1
    return accepted
