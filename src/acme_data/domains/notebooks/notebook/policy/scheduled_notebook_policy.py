"""Scheduled notebook policies: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.export_item.assignment.primary_export_cycle import (
    PrimaryExportCycle,
    primary_export_cycle_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledNotebookPolicyStatus(StrEnum):
    """Where a scheduled notebook policy is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ScheduledNotebookPolicy:
    """A scheduled notebook policy as the notebook team keeps it."""

    code: str
    label: str
    floor_value: float
    accuracy: float
    source: str
    status: ScheduledNotebookPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledNotebookPolicyStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ScheduledNotebookPolicyStatus) -> bool:
        match self.status:
            case ScheduledNotebookPolicyStatus.PROPOSED:
                return next_ == ScheduledNotebookPolicyStatus.APPROVED or next_ == ScheduledNotebookPolicyStatus.WITHDRAWN
            case ScheduledNotebookPolicyStatus.APPROVED:
                match next_:
                    case ScheduledNotebookPolicyStatus.REJECTED:
                        return True
                return False
            case ScheduledNotebookPolicyStatus.REJECTED:
                return next_ == ScheduledNotebookPolicyStatus.WITHDRAWN
        return False

    def move_to(self, next_: ScheduledNotebookPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled notebook policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'scheduled notebook policy'} {self.code}"

    def weighted_load(self) -> float:
        return round(self.floor_value * self.accuracy, 2)

    def copy(self) -> ScheduledNotebookPolicy:
        return ScheduledNotebookPolicy(
            code=self.code,
            label=self.label,
            floor_value=self.floor_value,
            accuracy=self.accuracy,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_scheduled_notebook_policy(code: str, label: str) -> ScheduledNotebookPolicy:
    """Starts a scheduled notebook policy in status proposed."""
    return ScheduledNotebookPolicy(
        code=code,
        label=label,
        floor_value=0.0,
        accuracy=0.0,
        source="",
        status=ScheduledNotebookPolicyStatus.PROPOSED,
    )


class ScheduledNotebookPolicyRule(Protocol):
    """A rule a scheduled notebook policy must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledNotebookPolicy) -> list[str]: ...


@dataclass
class ScheduledNotebookPolicyRequiredCodeRule:
    message: str

    def check(self, item: ScheduledNotebookPolicy) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledNotebookPolicyFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledNotebookPolicy) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledNotebookPolicyAllowedSourceRule:
    allowed: list[str]

    def check(self, item: ScheduledNotebookPolicy) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.source) in self.allowed:
            return [f"source {item.source} is expired"]
        return []


@dataclass
class ScheduledNotebookPolicyRequiredSourceRule:
    message: str

    def check(self, item: ScheduledNotebookPolicy) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledNotebookPolicyValidator:
    """Runs every rule of a scheduled notebook policy."""

    rules: list[ScheduledNotebookPolicyRule]

    def validate(self, item: ScheduledNotebookPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledNotebookPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledNotebookPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_notebook_policy_validator() -> ScheduledNotebookPolicyValidator:
    return ScheduledNotebookPolicyValidator(
        rules=[ScheduledNotebookPolicyRequiredCodeRule(message="scheduled notebook policy needs an entry"), ScheduledNotebookPolicyFloorValueRangeRule(min=5.4, max=3530.4), ScheduledNotebookPolicyAllowedSourceRule(allowed=["primary", "weighted"]), ScheduledNotebookPolicyRequiredSourceRule(message="scheduled notebook policy needs this field")],
    )


class ScheduledNotebookPolicyStore(Protocol):
    """Keeps scheduled notebook policies by code."""

    def find(self, code: str) -> ScheduledNotebookPolicy | None: ...

    def save(self, item: ScheduledNotebookPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledNotebookPolicy]: ...


@dataclass
class MemoryScheduledNotebookPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledNotebookPolicy]
    order: list[str]

    def find(self, code: str) -> ScheduledNotebookPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledNotebookPolicy) -> None:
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

    def list(self) -> list[ScheduledNotebookPolicy]:
        out: list[ScheduledNotebookPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_notebook_policy_store() -> ScheduledNotebookPolicyStore:
    return MemoryScheduledNotebookPolicyStore(items={}, order=[])


@dataclass
class CachedScheduledNotebookPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledNotebookPolicyStore
    entries: dict[str, ScheduledNotebookPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledNotebookPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledNotebookPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledNotebookPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledNotebookPolicy]:
        return self.inner.list()


def new_cached_scheduled_notebook_policy_store(
    inner: MemoryScheduledNotebookPolicyStore,
    ttl: int,
    clock: Clock,
) -> ScheduledNotebookPolicyStore:
    return CachedScheduledNotebookPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledNotebookPolicyQuery:
    """Selects scheduled notebook policies. Empty fields match all."""

    source: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledNotebookPolicy) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledNotebookPolicy]) -> list[ScheduledNotebookPolicy]:
        matched: list[ScheduledNotebookPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_notebook_policies(
    store: ScheduledNotebookPolicyStore,
    query: ScheduledNotebookPolicyQuery,
) -> list[ScheduledNotebookPolicy]:
    return query.apply(store.list())


class ScheduledNotebookPolicyStep(Protocol):
    """One step of the scheduled notebook policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledNotebookPolicy, value: float) -> float: ...


@dataclass
class MinimumScheduledNotebookPolicyAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledNotebookPolicy, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedScheduledNotebookPolicyAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledNotebookPolicy, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledNotebookPolicyFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: ScheduledNotebookPolicy, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class ScheduledNotebookPolicyEngine:
    """Runs the scheduled notebook policy steps in order and keeps a trace of each."""

    steps: list[ScheduledNotebookPolicyStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ScheduledNotebookPolicy) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledNotebookPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_scheduled_notebook_policy_engine(flags: Registry) -> ScheduledNotebookPolicyEngine:
    return ScheduledNotebookPolicyEngine(
        steps=[MinimumScheduledNotebookPolicyAdjuster(minimum=27.5), FlaggedScheduledNotebookPolicyAdjuster(flags=flags, flag="scheduled-notebook-policy-capped", percent=-4.2), ScheduledNotebookPolicyFloorValueOffsetAdjuster(weight=0.71)],
        trace=[],
        floor=0.2,
        ceiling=46279.0,
    )


@dataclass
class ScheduledNotebookPolicyView:
    """How screens and exports show a scheduled notebook policy."""

    code: str
    label: str
    floor_value_text: str
    accuracy: str
    source_text: str
    status_label: str


def to_scheduled_notebook_policy_view(item: ScheduledNotebookPolicy) -> ScheduledNotebookPolicyView:
    return ScheduledNotebookPolicyView(
        code=item.code,
        label=item.label,
        floor_value_text=format(item.floor_value, ".2f"),
        accuracy=format(item.accuracy, ".2f"),
        source_text=item.source,
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_notebook_policy_views(items: list[ScheduledNotebookPolicy]) -> list[ScheduledNotebookPolicyView]:
    views: list[ScheduledNotebookPolicyView] = []
    for item in items:
        views.append(to_scheduled_notebook_policy_view(item))
    return views


def sum_scheduled_notebook_policy_view(view: ScheduledNotebookPolicyView) -> float:
    parsed_floor_value = float(view.floor_value_text)
    parsed_accuracy = float(view.accuracy)
    return parsed_floor_value + parsed_accuracy


@dataclass
class ScheduledNotebookPolicyReport:
    """Totals of scheduled notebook policies by source."""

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


def build_scheduled_notebook_policy_report(
    title: str,
    items: list[ScheduledNotebookPolicy],
    clock: Clock,
) -> ScheduledNotebookPolicyReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledNotebookPolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ScheduledNotebookPolicyManager:
    """Moves scheduled notebook policies through their life cycle and keeps a journal of what it did."""

    store: ScheduledNotebookPolicyStore
    validator: ScheduledNotebookPolicyValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledNotebookPolicyEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled notebook policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledNotebookPolicyStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled notebook policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledNotebookPolicyStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled notebook policy {code} not found")
        result = self.engine.price(item)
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


def new_scheduled_notebook_policy_manager(
    store: ScheduledNotebookPolicyStore,
    clock: Clock,
    flags: Registry,
) -> ScheduledNotebookPolicyManager:
    return ScheduledNotebookPolicyManager(
        store=store,
        validator=default_scheduled_notebook_policy_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_notebook_policy_engine(flags),
    )


def normalize_scheduled_notebook_policy_code(code: str) -> str:
    """Puts a scheduled notebook policy code in its canonical SNP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SNP-"):
        return clean
    return f"SNP-{clean.replace(' ', '-')}"


def scheduled_notebook_policy_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_primary_export_cycles_for_policy(items: list[PrimaryExportCycle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_scheduled_notebook_policies_from_cycle(items: list[PrimaryExportCycle]) -> list[ScheduledNotebookPolicy]:
    out: list[ScheduledNotebookPolicy] = []
    for item in items:
        derived = new_scheduled_notebook_policy(item.code + "-next", item.label())
        out.append(derived)
    return out


def summarize_scheduled_notebook_policy(item: ScheduledNotebookPolicy) -> str:
    return primary_export_cycle_bucket(item.weighted_load())
