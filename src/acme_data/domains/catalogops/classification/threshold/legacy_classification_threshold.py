"""Legacy classification thresholds: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LegacyClassificationThresholdStatus(StrEnum):
    """Where a legacy classification threshold is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LegacyClassificationThreshold:
    """The record of a legacy classification threshold and its current status."""

    code: str
    label: str
    budget: float
    archived: bool
    schema_version: int
    ends_at: int
    locale: str
    category: str
    status: LegacyClassificationThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyClassificationThresholdStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LegacyClassificationThresholdStatus) -> bool:
        match self.status:
            case LegacyClassificationThresholdStatus.DRAFT:
                match next_:
                    case LegacyClassificationThresholdStatus.ACTIVE | LegacyClassificationThresholdStatus.CLOSED:
                        return True
                return False
            case LegacyClassificationThresholdStatus.PENDING:
                match next_:
                    case LegacyClassificationThresholdStatus.CLOSED:
                        return True
                return False
            case LegacyClassificationThresholdStatus.ACTIVE:
                match next_:
                    case LegacyClassificationThresholdStatus.CLOSED:
                        return True
                return False
            case LegacyClassificationThresholdStatus.SUSPENDED:
                return next_ == LegacyClassificationThresholdStatus.CLOSED
        return False

    def move_to(self, next_: LegacyClassificationThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy classification threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{'legacy classification threshold'} {self.code}"

    def adjusted_total(self) -> float:
        return round(float(self.ends_at) + self.budget, 2)

    def copy(self) -> LegacyClassificationThreshold:
        return LegacyClassificationThreshold(
            code=self.code,
            label=self.label,
            budget=self.budget,
            archived=self.archived,
            schema_version=self.schema_version,
            ends_at=self.ends_at,
            locale=self.locale,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_legacy_classification_threshold(code: str, label: str) -> LegacyClassificationThreshold:
    """Starts a legacy classification threshold in status draft."""
    return LegacyClassificationThreshold(
        code=code,
        label=label,
        budget=0.0,
        archived=False,
        schema_version=0,
        ends_at=0,
        locale="",
        category="",
        status=LegacyClassificationThresholdStatus.DRAFT,
    )


class LegacyClassificationThresholdRule(Protocol):
    """A rule a legacy classification threshold must pass. Check returns its problems, or none."""

    def check(self, item: LegacyClassificationThreshold) -> list[str]: ...


@dataclass
class LegacyClassificationThresholdLabelLengthRule:
    max_length: int

    def check(self, item: LegacyClassificationThreshold) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyClassificationThresholdBudgetRangeRule:
    min: float
    max: float

    def check(self, item: LegacyClassificationThreshold) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyClassificationThresholdRequiredCategoryRule:
    message: str

    def check(self, item: LegacyClassificationThreshold) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyClassificationThresholdRequiredLabelRule:
    message: str

    def check(self, item: LegacyClassificationThreshold) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyClassificationThresholdCategoryLengthRule:
    max_length: int

    def check(self, item: LegacyClassificationThreshold) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyClassificationThresholdValidator:
    """Runs every rule of a legacy classification threshold."""

    rules: list[LegacyClassificationThresholdRule]

    def validate(self, item: LegacyClassificationThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyClassificationThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyClassificationThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_classification_threshold_validator() -> LegacyClassificationThresholdValidator:
    return LegacyClassificationThresholdValidator(
        rules=[LegacyClassificationThresholdLabelLengthRule(max_length=32), LegacyClassificationThresholdBudgetRangeRule(min=4.9, max=712.7), LegacyClassificationThresholdRequiredCategoryRule(message="legacy classification threshold needs this field"), LegacyClassificationThresholdRequiredLabelRule(message="legacy classification threshold needs an entry"), LegacyClassificationThresholdCategoryLengthRule(max_length=64)],
    )


class LegacyClassificationThresholdStore(Protocol):
    """Keeps legacy classification thresholds by code."""

    def find(self, code: str) -> LegacyClassificationThreshold | None: ...

    def save(self, item: LegacyClassificationThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyClassificationThreshold]: ...


@dataclass
class MemoryLegacyClassificationThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyClassificationThreshold]
    order: list[str]

    def find(self, code: str) -> LegacyClassificationThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyClassificationThreshold) -> None:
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

    def list(self) -> list[LegacyClassificationThreshold]:
        out: list[LegacyClassificationThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_classification_threshold_store() -> LegacyClassificationThresholdStore:
    return MemoryLegacyClassificationThresholdStore(items={}, order=[])


@dataclass
class CachedLegacyClassificationThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyClassificationThresholdStore
    entries: dict[str, LegacyClassificationThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyClassificationThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyClassificationThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyClassificationThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyClassificationThreshold]:
        return self.inner.list()


def new_cached_legacy_classification_threshold_store(
    inner: MemoryLegacyClassificationThresholdStore,
    ttl: int,
    clock: Clock,
) -> LegacyClassificationThresholdStore:
    return CachedLegacyClassificationThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyClassificationThresholdQuery:
    """Selects legacy classification thresholds. Empty fields match all."""

    locale: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyClassificationThreshold) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyClassificationThreshold]) -> list[LegacyClassificationThreshold]:
        matched: list[LegacyClassificationThreshold] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_classification_thresholds(
    store: LegacyClassificationThresholdStore,
    query: LegacyClassificationThresholdQuery,
) -> list[LegacyClassificationThreshold]:
    return query.apply(store.list())


@dataclass
class LegacyClassificationThresholdView:
    """How screens and exports show a legacy classification threshold."""

    code_text: str
    label: str
    budget: str
    archived_text: str
    schema_version_text: str
    ends_at: str
    locale_text: str
    category_text: str
    status_label: str


def to_legacy_classification_threshold_view(
    item: LegacyClassificationThreshold,
) -> LegacyClassificationThresholdView:
    return LegacyClassificationThresholdView(
        code_text=item.code,
        label=item.label,
        budget=format(item.budget, ".2f"),
        archived_text=f"{item.archived}",
        schema_version_text=str(item.schema_version),
        ends_at=str(item.ends_at),
        locale_text=truncate(item.locale, 80),
        category_text=truncate(item.category, 40),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_classification_threshold_views(
    items: list[LegacyClassificationThreshold],
) -> list[LegacyClassificationThresholdView]:
    views: list[LegacyClassificationThresholdView] = []
    for item in items:
        views.append(to_legacy_classification_threshold_view(item))
    return views


def sum_legacy_classification_threshold_view(view: LegacyClassificationThresholdView) -> float:
    parsed_budget = float(view.budget)
    parsed_schema_version = int(view.schema_version_text)
    parsed_ends_at = int(view.ends_at)
    return parsed_budget + float(parsed_schema_version) + float(parsed_ends_at)


@dataclass
class LegacyClassificationThresholdReport:
    """Totals of legacy classification thresholds by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_legacy_classification_threshold_report(
    title: str,
    items: list[LegacyClassificationThreshold],
    clock: Clock,
) -> LegacyClassificationThresholdReport:
    groups: dict[str, list[LegacyClassificationThreshold]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyClassificationThreshold] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_total()), 2)
        counts[key] = len(members)
    return LegacyClassificationThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_legacy_classification_threshold() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-classification-threshold")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def legacy_classification_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.26
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_legacy_classification_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def legacy_classification_threshold_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
