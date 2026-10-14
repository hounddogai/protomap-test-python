"""Weighted export variances: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedExportVarianceStatus(StrEnum):
    """Where a weighted export variance is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class WeightedExportVariance:
    """The record of a weighted export variance and its current status."""

    code: str
    label: str
    ends_at: int
    limit: int
    feature_name: str
    active: bool
    duration_minutes: int
    status: WeightedExportVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedExportVarianceStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: WeightedExportVarianceStatus) -> bool:
        match self.status:
            case WeightedExportVarianceStatus.PROPOSED:
                return next_ == WeightedExportVarianceStatus.WITHDRAWN
            case WeightedExportVarianceStatus.APPROVED:
                match next_:
                    case WeightedExportVarianceStatus.REJECTED:
                        return True
                return False
            case WeightedExportVarianceStatus.REJECTED:
                match next_:
                    case WeightedExportVarianceStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedExportVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted export variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{'weighted export variance'} {self.code}"

    def net_volume(self) -> float:
        return round(float(self.limit) + float(self.ends_at), 2)

    def copy(self) -> WeightedExportVariance:
        return WeightedExportVariance(
            code=self.code,
            label=self.label,
            ends_at=self.ends_at,
            limit=self.limit,
            feature_name=self.feature_name,
            active=self.active,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_weighted_export_variance(code: str, label: str) -> WeightedExportVariance:
    """Starts a weighted export variance in status proposed."""
    return WeightedExportVariance(
        code=code,
        label=label,
        ends_at=0,
        limit=0,
        feature_name="",
        active=False,
        duration_minutes=0,
        status=WeightedExportVarianceStatus.PROPOSED,
    )


class WeightedExportVarianceRule(Protocol):
    """A rule a weighted export variance must pass. Check returns its problems, or none."""

    def check(self, item: WeightedExportVariance) -> list[str]: ...


@dataclass
class WeightedExportVarianceFeatureNameLengthRule:
    max_length: int

    def check(self, item: WeightedExportVariance) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedExportVarianceActiveGuardRule:
    limit: int

    def check(self, item: WeightedExportVariance) -> list[str]:
        if item.active and item.ends_at > self.limit:
            return [f"ends at {item.ends_at} exceeds {self.limit} while active"]
        return []


@dataclass
class WeightedExportVarianceRequiredCodeRule:
    message: str

    def check(self, item: WeightedExportVariance) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedExportVarianceValidator:
    """Runs every rule of a weighted export variance."""

    rules: list[WeightedExportVarianceRule]

    def validate(self, item: WeightedExportVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedExportVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedExportVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_export_variance_validator() -> WeightedExportVarianceValidator:
    return WeightedExportVarianceValidator(
        rules=[WeightedExportVarianceFeatureNameLengthRule(max_length=86400), WeightedExportVarianceActiveGuardRule(limit=1000), WeightedExportVarianceRequiredCodeRule(message="weighted export variance needs a value")],
    )


class WeightedExportVarianceStore(Protocol):
    """Keeps weighted export variances by code."""

    def find(self, code: str) -> WeightedExportVariance | None: ...

    def save(self, item: WeightedExportVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedExportVariance]: ...


@dataclass
class MemoryWeightedExportVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedExportVariance]
    order: list[str]

    def find(self, code: str) -> WeightedExportVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedExportVariance) -> None:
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

    def list(self) -> list[WeightedExportVariance]:
        out: list[WeightedExportVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_export_variance_store() -> WeightedExportVarianceStore:
    return MemoryWeightedExportVarianceStore(items={}, order=[])


@dataclass
class CachedWeightedExportVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedExportVarianceStore
    entries: dict[str, WeightedExportVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedExportVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedExportVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedExportVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedExportVariance]:
        return self.inner.list()


def new_cached_weighted_export_variance_store(
    inner: MemoryWeightedExportVarianceStore,
    ttl: int,
    clock: Clock,
) -> WeightedExportVarianceStore:
    return CachedWeightedExportVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedExportVarianceQuery:
    """Selects weighted export variances. Empty fields match all."""

    label: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedExportVariance) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedExportVariance]) -> list[WeightedExportVariance]:
        matched: list[WeightedExportVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_export_variances(
    store: WeightedExportVarianceStore,
    query: WeightedExportVarianceQuery,
) -> list[WeightedExportVariance]:
    return query.apply(store.list())


@dataclass
class WeightedExportVarianceView:
    """How screens and exports show a weighted export variance."""

    code_text: str
    label: str
    ends_at: str
    limit_text: str
    feature_name: str
    active: str
    duration_minutes: str
    status_label: str


def to_weighted_export_variance_view(item: WeightedExportVariance) -> WeightedExportVarianceView:
    return WeightedExportVarianceView(
        code_text=item.code,
        label=item.label,
        ends_at=str(item.ends_at),
        limit_text=str(item.limit),
        feature_name=item.feature_name,
        active=f"{item.active}",
        duration_minutes=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_export_variance_views(items: list[WeightedExportVariance]) -> list[WeightedExportVarianceView]:
    views: list[WeightedExportVarianceView] = []
    for item in items:
        views.append(to_weighted_export_variance_view(item))
    return views


def sum_weighted_export_variance_view(view: WeightedExportVarianceView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_limit = int(view.limit_text)
    parsed_duration_minutes = int(view.duration_minutes)
    return float(parsed_ends_at) + float(parsed_limit) + float(parsed_duration_minutes)


@dataclass
class WeightedExportVarianceReport:
    """Totals of weighted export variances by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_weighted_export_variance_report(
    title: str,
    items: list[WeightedExportVariance],
    clock: Clock,
) -> WeightedExportVarianceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_volume()
        counts[key] = counts.get(key, 0) + 1
    return WeightedExportVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class WeightedExportVarianceManager:
    """Moves weighted export variances through their life cycle and keeps a journal of what it did."""

    store: WeightedExportVarianceStore
    validator: WeightedExportVarianceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted export variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedExportVarianceStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted export variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedExportVarianceStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_weighted_export_variance_manager(
    store: WeightedExportVarianceStore,
    clock: Clock,
) -> WeightedExportVarianceManager:
    return WeightedExportVarianceManager(
        store=store,
        validator=default_weighted_export_variance_validator(),
        clock=clock,
        journal=[],
    )


def classify_weighted_export_variance(score: float) -> str:
    """Names the band a weighted export variance score falls in."""
    if score < 37.6:
        return "high"
    if score < 53.0:
        return "medium"
    if score < 83.2:
        return "elevated"
    return "critical"


def merge_weighted_export_variance_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def weighted_export_variance_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 31190.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 31190.0:
            break
        spent += amount
        accepted += 1
    return accepted


def weighted_export_variance_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
