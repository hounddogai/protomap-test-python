"""Legacy cell run cycles: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyCellRunCycleStatus(StrEnum):
    """Where a legacy cell run cycle is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LegacyCellRunCycle:
    """The record of a legacy cell run cycle and its current status."""

    code: str
    name: str
    drift: float
    external_ref: str
    schema_version: int
    updated_at: int
    feature_name: str
    owner_id: str
    status: LegacyCellRunCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyCellRunCycleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LegacyCellRunCycleStatus) -> bool:
        match self.status:
            case LegacyCellRunCycleStatus.OPEN:
                match next_:
                    case LegacyCellRunCycleStatus.IN_REVIEW:
                        return True
                return False
            case LegacyCellRunCycleStatus.IN_REVIEW:
                return next_ == LegacyCellRunCycleStatus.RESOLVED
            case LegacyCellRunCycleStatus.RESOLVED:
                return next_ == LegacyCellRunCycleStatus.REOPENED
            case LegacyCellRunCycleStatus.REOPENED:
                match next_:
                    case LegacyCellRunCycleStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyCellRunCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy cell run cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def net_exposure(self) -> float:
        return round(self.drift - float(self.updated_at), 2)

    def copy(self) -> LegacyCellRunCycle:
        return LegacyCellRunCycle(
            code=self.code,
            name=self.name,
            drift=self.drift,
            external_ref=self.external_ref,
            schema_version=self.schema_version,
            updated_at=self.updated_at,
            feature_name=self.feature_name,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_legacy_cell_run_cycle(code: str, name: str) -> LegacyCellRunCycle:
    """Starts a legacy cell run cycle in status open."""
    return LegacyCellRunCycle(
        code=code,
        name=name,
        drift=0.0,
        external_ref="",
        schema_version=0,
        updated_at=0,
        feature_name="",
        owner_id="",
        status=LegacyCellRunCycleStatus.OPEN,
    )


class LegacyCellRunCycleRule(Protocol):
    """A rule a legacy cell run cycle must pass. Check returns its problems, or none."""

    def check(self, item: LegacyCellRunCycle) -> list[str]: ...


@dataclass
class LegacyCellRunCycleRequiredCodeRule:
    message: str

    def check(self, item: LegacyCellRunCycle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyCellRunCycleSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: LegacyCellRunCycle) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class LegacyCellRunCycleNameLengthRule:
    max_length: int

    def check(self, item: LegacyCellRunCycle) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyCellRunCycleUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: LegacyCellRunCycle) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyCellRunCycleFeatureNameLengthRule:
    max_length: int

    def check(self, item: LegacyCellRunCycle) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyCellRunCycleExternalRefLengthRule:
    max_length: int

    def check(self, item: LegacyCellRunCycle) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyCellRunCycleValidator:
    """Runs every rule of a legacy cell run cycle."""

    rules: list[LegacyCellRunCycleRule]

    def validate(self, item: LegacyCellRunCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyCellRunCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyCellRunCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_cell_run_cycle_validator() -> LegacyCellRunCycleValidator:
    return LegacyCellRunCycleValidator(
        rules=[LegacyCellRunCycleRequiredCodeRule(message="legacy cell run cycle needs an entry"), LegacyCellRunCycleSchemaVersionRangeRule(min=16, max=32), LegacyCellRunCycleNameLengthRule(max_length=120), LegacyCellRunCycleUpdatedAtRangeRule(min=120, max=3600), LegacyCellRunCycleFeatureNameLengthRule(max_length=32), LegacyCellRunCycleExternalRefLengthRule(max_length=3600)],
    )


class LegacyCellRunCycleStore(Protocol):
    """Keeps legacy cell run cycles by code."""

    def find(self, code: str) -> LegacyCellRunCycle | None: ...

    def save(self, item: LegacyCellRunCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyCellRunCycle]: ...


@dataclass
class MemoryLegacyCellRunCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyCellRunCycle]
    order: list[str]

    def find(self, code: str) -> LegacyCellRunCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyCellRunCycle) -> None:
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

    def list(self) -> list[LegacyCellRunCycle]:
        out: list[LegacyCellRunCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_cell_run_cycle_store() -> LegacyCellRunCycleStore:
    return MemoryLegacyCellRunCycleStore(items={}, order=[])


@dataclass
class CachedLegacyCellRunCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyCellRunCycleStore
    entries: dict[str, LegacyCellRunCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyCellRunCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyCellRunCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyCellRunCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyCellRunCycle]:
        return self.inner.list()


def new_cached_legacy_cell_run_cycle_store(
    inner: MemoryLegacyCellRunCycleStore,
    ttl: int,
    clock: Clock,
) -> LegacyCellRunCycleStore:
    return CachedLegacyCellRunCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyCellRunCycleQuery:
    """Selects legacy cell run cycles. Empty fields match all."""

    name: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyCellRunCycle) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyCellRunCycle]) -> list[LegacyCellRunCycle]:
        matched: list[LegacyCellRunCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_cell_run_cycles(
    store: LegacyCellRunCycleStore,
    query: LegacyCellRunCycleQuery,
) -> list[LegacyCellRunCycle]:
    return query.apply(store.list())


@dataclass
class LegacyCellRunCycleView:
    """How screens and exports show a legacy cell run cycle."""

    code: str
    name_text: str
    drift: str
    external_ref: str
    schema_version: str
    updated_at_text: str
    feature_name: str
    owner_id_text: str
    status_label: str


def to_legacy_cell_run_cycle_view(item: LegacyCellRunCycle) -> LegacyCellRunCycleView:
    return LegacyCellRunCycleView(
        code=item.code,
        name_text=item.name,
        drift=format(item.drift, ".2f"),
        external_ref=item.external_ref,
        schema_version=str(item.schema_version),
        updated_at_text=str(item.updated_at),
        feature_name=item.feature_name,
        owner_id_text=item.owner_id,
        status_label=f"{item.status}".upper(),
    )


def to_legacy_cell_run_cycle_views(items: list[LegacyCellRunCycle]) -> list[LegacyCellRunCycleView]:
    views: list[LegacyCellRunCycleView] = []
    for item in items:
        views.append(to_legacy_cell_run_cycle_view(item))
    return views


def sum_legacy_cell_run_cycle_view(view: LegacyCellRunCycleView) -> float:
    parsed_drift = float(view.drift)
    parsed_schema_version = int(view.schema_version)
    parsed_updated_at = int(view.updated_at_text)
    return parsed_drift + float(parsed_schema_version) + float(parsed_updated_at)


@dataclass
class LegacyCellRunCycleReport:
    """Totals of legacy cell run cycles by name."""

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


def build_legacy_cell_run_cycle_report(
    title: str,
    items: list[LegacyCellRunCycle],
    clock: Clock,
) -> LegacyCellRunCycleReport:
    groups: dict[str, list[LegacyCellRunCycle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyCellRunCycle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_exposure()), 2)
        counts[key] = len(members)
    return LegacyCellRunCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def legacy_cell_run_cycle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.43
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_legacy_cell_run_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-cell-run-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def legacy_cell_run_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 12334.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 12334.0:
            break
        spent += amount
        accepted += 1
    return accepted
