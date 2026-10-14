"""Masking rule budgets: the record, its validation rules, stores, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.access_request.entry.access_request_preference import (
    classify_access_request_preference,
)
from acme_data.domains.governance.access_request.entry.access_request_window import AccessRequestWindow
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class MaskingRuleBudgetStatus(StrEnum):
    """Where a masking rule budget is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class MaskingRuleBudget:
    """One masking rule budget, with what the planners need to act on it."""

    code: str
    label: str
    threshold: float
    capacity: int
    region: str
    visible: bool
    attributes: dict[str, str]
    revision: int
    updated_at: int
    status: MaskingRuleBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MaskingRuleBudgetStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: MaskingRuleBudgetStatus) -> bool:
        match self.status:
            case MaskingRuleBudgetStatus.PROPOSED:
                return next_ == MaskingRuleBudgetStatus.APPROVED or next_ == MaskingRuleBudgetStatus.WITHDRAWN
            case MaskingRuleBudgetStatus.APPROVED:
                return next_ == MaskingRuleBudgetStatus.WITHDRAWN
            case MaskingRuleBudgetStatus.REJECTED:
                match next_:
                    case MaskingRuleBudgetStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: MaskingRuleBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"masking rule budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_total(self) -> float:
        return round(self.threshold - float(self.revision), 2)

    def copy(self) -> MaskingRuleBudget:
        return MaskingRuleBudget(
            code=self.code,
            label=self.label,
            threshold=self.threshold,
            capacity=self.capacity,
            region=self.region,
            visible=self.visible,
            attributes=self.attributes,
            revision=self.revision,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_masking_rule_budget(code: str, label: str) -> MaskingRuleBudget:
    """Starts a masking rule budget in status proposed."""
    return MaskingRuleBudget(
        code=code,
        label=label,
        threshold=0.0,
        capacity=0,
        region="",
        visible=False,
        attributes={},
        revision=0,
        updated_at=0,
        status=MaskingRuleBudgetStatus.PROPOSED,
    )


class MaskingRuleBudgetRule(Protocol):
    """A rule a masking rule budget must pass. Check returns its problems, or none."""

    def check(self, item: MaskingRuleBudget) -> list[str]: ...


@dataclass
class MaskingRuleBudgetCapacityRangeRule:
    min: int
    max: int

    def check(self, item: MaskingRuleBudget) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MaskingRuleBudgetLabelLengthRule:
    max_length: int

    def check(self, item: MaskingRuleBudget) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MaskingRuleBudgetUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: MaskingRuleBudget) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MaskingRuleBudgetRequiredRegionRule:
    message: str

    def check(self, item: MaskingRuleBudget) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class MaskingRuleBudgetRegionLengthRule:
    max_length: int

    def check(self, item: MaskingRuleBudget) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MaskingRuleBudgetRevisionRangeRule:
    min: int
    max: int

    def check(self, item: MaskingRuleBudget) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MaskingRuleBudgetValidator:
    """Runs every rule of a masking rule budget."""

    rules: list[MaskingRuleBudgetRule]

    def validate(self, item: MaskingRuleBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MaskingRuleBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MaskingRuleBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_masking_rule_budget_validator() -> MaskingRuleBudgetValidator:
    return MaskingRuleBudgetValidator(
        rules=[MaskingRuleBudgetCapacityRangeRule(min=64, max=1000), MaskingRuleBudgetLabelLengthRule(max_length=80), MaskingRuleBudgetUpdatedAtRangeRule(min=32, max=64), MaskingRuleBudgetRequiredRegionRule(message="masking rule budget needs a value"), MaskingRuleBudgetRegionLengthRule(max_length=86400), MaskingRuleBudgetRevisionRangeRule(min=16, max=80)],
    )


class MaskingRuleBudgetStore(Protocol):
    """Keeps masking rule budgets by code."""

    def find(self, code: str) -> MaskingRuleBudget | None: ...

    def save(self, item: MaskingRuleBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MaskingRuleBudget]: ...


@dataclass
class MemoryMaskingRuleBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MaskingRuleBudget]
    order: list[str]

    def find(self, code: str) -> MaskingRuleBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MaskingRuleBudget) -> None:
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

    def list(self) -> list[MaskingRuleBudget]:
        out: list[MaskingRuleBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_masking_rule_budget_store() -> MaskingRuleBudgetStore:
    return MemoryMaskingRuleBudgetStore(items={}, order=[])


@dataclass
class CachedMaskingRuleBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMaskingRuleBudgetStore
    entries: dict[str, MaskingRuleBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MaskingRuleBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MaskingRuleBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MaskingRuleBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MaskingRuleBudget]:
        return self.inner.list()


def new_cached_masking_rule_budget_store(
    inner: MemoryMaskingRuleBudgetStore,
    ttl: int,
    clock: Clock,
) -> MaskingRuleBudgetStore:
    return CachedMaskingRuleBudgetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MaskingRuleBudgetQuery:
    """Selects masking rule budgets. Empty fields match all."""

    region: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: MaskingRuleBudget) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MaskingRuleBudget]) -> list[MaskingRuleBudget]:
        matched: list[MaskingRuleBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_masking_rule_budgets(
    store: MaskingRuleBudgetStore,
    query: MaskingRuleBudgetQuery,
) -> list[MaskingRuleBudget]:
    return query.apply(store.list())


@dataclass
class MaskingRuleBudgetView:
    """How screens and exports show a masking rule budget."""

    code_text: str
    label: str
    threshold_text: str
    capacity_text: str
    region_text: str
    visible_text: str
    revision: str
    updated_at: str
    status_label: str


def to_masking_rule_budget_view(item: MaskingRuleBudget) -> MaskingRuleBudgetView:
    return MaskingRuleBudgetView(
        code_text=item.code,
        label=truncate(item.label, 80),
        threshold_text=format(item.threshold, ".2f"),
        capacity_text=str(item.capacity),
        region_text=item.region,
        visible_text=f"{item.visible}",
        revision=str(item.revision),
        updated_at=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_masking_rule_budget_views(items: list[MaskingRuleBudget]) -> list[MaskingRuleBudgetView]:
    views: list[MaskingRuleBudgetView] = []
    for item in items:
        views.append(to_masking_rule_budget_view(item))
    return views


def sum_masking_rule_budget_view(view: MaskingRuleBudgetView) -> float:
    parsed_threshold = float(view.threshold_text)
    parsed_capacity = int(view.capacity_text)
    parsed_revision = int(view.revision)
    return parsed_threshold + float(parsed_capacity) + float(parsed_revision)


@dataclass
class MaskingRuleBudgetReport:
    """Totals of masking rule budgets by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_masking_rule_budget_report(
    title: str,
    items: list[MaskingRuleBudget],
    clock: Clock,
) -> MaskingRuleBudgetReport:
    groups: dict[str, list[MaskingRuleBudget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[MaskingRuleBudget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return MaskingRuleBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_masking_rule_budget_code(code: str) -> str:
    """Puts a masking rule budget code in its canonical MRB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MRB-"):
        return clean
    return f"MRB-{clean.replace(' ', '-')}"


def masking_rule_budget_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 94033.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 94033.0:
            break
        spent += amount
        accepted += 1
    return accepted


def masking_rule_budget_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def masking_rule_budget_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def summarize_access_request_windows_for_budget(items: list[AccessRequestWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_masking_rule_budgets_from_window(items: list[AccessRequestWindow]) -> list[MaskingRuleBudget]:
    out: list[MaskingRuleBudget] = []
    for item in items:
        derived = new_masking_rule_budget(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def estimate_masking_rule_budget(item: MaskingRuleBudget) -> str:
    return classify_access_request_preference(item.projected_total())
