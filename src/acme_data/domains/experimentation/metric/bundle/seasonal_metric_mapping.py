"""Seasonal metric mappings: the record, its validation rules, stores, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.guardrail.guardrail_group.default_guardrail_group import (
    DefaultGuardrailGroup,
)
from acme_data.domains.experimentation.guardrail.guardrail_group.guardrail_profile import (
    normalize_guardrail_profile_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SeasonalMetricMappingStatus(StrEnum):
    """Where a seasonal metric mapping is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class SeasonalMetricMapping:
    """The record of a seasonal metric mapping and its current status."""

    code: str
    name: str
    tags: list[str]
    column: str
    title: str
    currency: str
    ratio: float
    threshold: float
    updated_at: int
    partition: str
    retries: int
    status: SeasonalMetricMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalMetricMappingStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: SeasonalMetricMappingStatus) -> bool:
        match self.status:
            case SeasonalMetricMappingStatus.OPEN:
                return next_ == SeasonalMetricMappingStatus.REOPENED or next_ == SeasonalMetricMappingStatus.ARCHIVED
            case SeasonalMetricMappingStatus.IN_REVIEW:
                return next_ == SeasonalMetricMappingStatus.REOPENED or next_ == SeasonalMetricMappingStatus.ARCHIVED
            case SeasonalMetricMappingStatus.RESOLVED:
                return next_ == SeasonalMetricMappingStatus.REOPENED or next_ == SeasonalMetricMappingStatus.ARCHIVED
            case SeasonalMetricMappingStatus.REOPENED:
                return next_ == SeasonalMetricMappingStatus.ARCHIVED
        return False

    def move_to(self, next_: SeasonalMetricMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal metric mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_total(self) -> float:
        return round(self.threshold - float(self.retries), 2)

    def copy(self) -> SeasonalMetricMapping:
        return SeasonalMetricMapping(
            code=self.code,
            name=self.name,
            tags=self.tags,
            column=self.column,
            title=self.title,
            currency=self.currency,
            ratio=self.ratio,
            threshold=self.threshold,
            updated_at=self.updated_at,
            partition=self.partition,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_seasonal_metric_mapping(code: str, name: str) -> SeasonalMetricMapping:
    """Starts a seasonal metric mapping in status open."""
    return SeasonalMetricMapping(
        code=code,
        name=name,
        tags=[],
        column="",
        title="",
        currency="",
        ratio=0.0,
        threshold=0.0,
        updated_at=0,
        partition="",
        retries=0,
        status=SeasonalMetricMappingStatus.OPEN,
    )


class SeasonalMetricMappingRule(Protocol):
    """A rule a seasonal metric mapping must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalMetricMapping) -> list[str]: ...


@dataclass
class SeasonalMetricMappingRequiredNameRule:
    message: str

    def check(self, item: SeasonalMetricMapping) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalMetricMappingRequiredCodeRule:
    message: str

    def check(self, item: SeasonalMetricMapping) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalMetricMappingThresholdRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalMetricMapping) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalMetricMappingCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalMetricMapping) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalMetricMappingValidator:
    """Runs every rule of a seasonal metric mapping."""

    rules: list[SeasonalMetricMappingRule]

    def validate(self, item: SeasonalMetricMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalMetricMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalMetricMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_metric_mapping_validator() -> SeasonalMetricMappingValidator:
    return SeasonalMetricMappingValidator(
        rules=[SeasonalMetricMappingRequiredNameRule(message="seasonal metric mapping needs an entry"), SeasonalMetricMappingRequiredCodeRule(message="seasonal metric mapping needs a value"), SeasonalMetricMappingThresholdRangeRule(min=0.1, max=4770.9), SeasonalMetricMappingCodePrefixRule(prefix="ACM")],
    )


class SeasonalMetricMappingStore(Protocol):
    """Keeps seasonal metric mappings by code."""

    def find(self, code: str) -> SeasonalMetricMapping | None: ...

    def save(self, item: SeasonalMetricMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalMetricMapping]: ...


@dataclass
class MemorySeasonalMetricMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalMetricMapping]
    order: list[str]

    def find(self, code: str) -> SeasonalMetricMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalMetricMapping) -> None:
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

    def list(self) -> list[SeasonalMetricMapping]:
        out: list[SeasonalMetricMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_metric_mapping_store() -> SeasonalMetricMappingStore:
    return MemorySeasonalMetricMappingStore(items={}, order=[])


@dataclass
class CachedSeasonalMetricMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalMetricMappingStore
    entries: dict[str, SeasonalMetricMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalMetricMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalMetricMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalMetricMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalMetricMapping]:
        return self.inner.list()


def new_cached_seasonal_metric_mapping_store(
    inner: MemorySeasonalMetricMappingStore,
    ttl: int,
    clock: Clock,
) -> SeasonalMetricMappingStore:
    return CachedSeasonalMetricMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalMetricMappingQuery:
    """Selects seasonal metric mappings. Empty fields match all."""

    name: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalMetricMapping) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalMetricMapping]) -> list[SeasonalMetricMapping]:
        matched: list[SeasonalMetricMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_metric_mappings(
    store: SeasonalMetricMappingStore,
    query: SeasonalMetricMappingQuery,
) -> list[SeasonalMetricMapping]:
    return query.apply(store.list())


@dataclass
class SeasonalMetricMappingView:
    """How screens and exports show a seasonal metric mapping."""

    code_text: str
    name_text: str
    column: str
    title: str
    currency_text: str
    ratio_text: str
    threshold: str
    updated_at: str
    partition_text: str
    retries_text: str
    status_label: str


def to_seasonal_metric_mapping_view(item: SeasonalMetricMapping) -> SeasonalMetricMappingView:
    return SeasonalMetricMappingView(
        code_text=truncate(item.code, 120),
        name_text=item.name,
        column=item.column,
        title=truncate(item.title, 120),
        currency_text=item.currency,
        ratio_text=format(item.ratio, ".2f"),
        threshold=format(item.threshold, ".2f"),
        updated_at=str(item.updated_at),
        partition_text=truncate(item.partition, 120),
        retries_text=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_metric_mapping_views(items: list[SeasonalMetricMapping]) -> list[SeasonalMetricMappingView]:
    views: list[SeasonalMetricMappingView] = []
    for item in items:
        views.append(to_seasonal_metric_mapping_view(item))
    return views


def sum_seasonal_metric_mapping_view(view: SeasonalMetricMappingView) -> float:
    parsed_ratio = float(view.ratio_text)
    parsed_threshold = float(view.threshold)
    parsed_updated_at = int(view.updated_at)
    return parsed_ratio + parsed_threshold + float(parsed_updated_at)


@dataclass
class SeasonalMetricMappingReport:
    """Totals of seasonal metric mappings by name."""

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


def build_seasonal_metric_mapping_report(
    title: str,
    items: list[SeasonalMetricMapping],
    clock: Clock,
) -> SeasonalMetricMappingReport:
    groups: dict[str, list[SeasonalMetricMapping]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalMetricMapping] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_total()), 2)
        counts[key] = len(members)
    return SeasonalMetricMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def seasonal_metric_mapping_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_seasonal_metric_mapping(score: float) -> str:
    """Names the band a seasonal metric mapping score falls in."""
    if score < 42.5:
        return "watch"
    if score < 90.0:
        return "high"
    return "minimal"


def merge_seasonal_metric_mapping_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_seasonal_metric_mapping_code(code: str) -> str:
    """Puts a seasonal metric mapping code in its canonical SMM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SMM-"):
        return clean
    return f"SMM-{clean.replace(' ', '-')}"


def summarize_default_guardrail_groups_for_mapping(items: list[DefaultGuardrailGroup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_seasonal_metric_mappings_from_group(items: list[DefaultGuardrailGroup]) -> list[SeasonalMetricMapping]:
    out: list[SeasonalMetricMapping] = []
    for item in items:
        derived = new_seasonal_metric_mapping(item.code + "-plan", item.label())
        out.append(derived)
    return out


def estimate_seasonal_metric_mapping(item: SeasonalMetricMapping) -> str:
    return normalize_guardrail_profile_code(item.code)
