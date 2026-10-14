"""Lenient metric mappings: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize, truncate


class LenientMetricMappingStatus(StrEnum):
    """Where a lenient metric mapping is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LenientMetricMapping:
    """A lenient metric mapping as the metric team keeps it."""

    code: str
    name: str
    label: str
    freshness_hours: int
    locale: str
    floor_value: float
    status: LenientMetricMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientMetricMappingStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LenientMetricMappingStatus) -> bool:
        match self.status:
            case LenientMetricMappingStatus.OPEN:
                return next_ == LenientMetricMappingStatus.REOPENED
            case LenientMetricMappingStatus.IN_REVIEW:
                return next_ == LenientMetricMappingStatus.REOPENED
            case LenientMetricMappingStatus.RESOLVED:
                return next_ == LenientMetricMappingStatus.REOPENED
            case LenientMetricMappingStatus.REOPENED:
                match next_:
                    case LenientMetricMappingStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientMetricMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient metric mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.name}]"

    def weighted_exposure(self) -> float:
        return round(self.floor_value + float(self.freshness_hours), 2)

    def copy(self) -> LenientMetricMapping:
        return LenientMetricMapping(
            code=self.code,
            name=self.name,
            label=self.label,
            freshness_hours=self.freshness_hours,
            locale=self.locale,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_lenient_metric_mapping(code: str, name: str) -> LenientMetricMapping:
    """Starts a lenient metric mapping in status open."""
    return LenientMetricMapping(
        code=code,
        name=name,
        label="",
        freshness_hours=0,
        locale="",
        floor_value=0.0,
        status=LenientMetricMappingStatus.OPEN,
    )


class LenientMetricMappingRule(Protocol):
    """A rule a lenient metric mapping must pass. Check returns its problems, or none."""

    def check(self, item: LenientMetricMapping) -> list[str]: ...


@dataclass
class LenientMetricMappingRequiredLabelRule:
    message: str

    def check(self, item: LenientMetricMapping) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientMetricMappingFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: LenientMetricMapping) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientMetricMappingCodeLengthRule:
    max_length: int

    def check(self, item: LenientMetricMapping) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientMetricMappingCodePrefixRule:
    prefix: str

    def check(self, item: LenientMetricMapping) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientMetricMappingAllowedCodeRule:
    allowed: list[str]

    def check(self, item: LenientMetricMapping) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is above maximum"]
        return []


@dataclass
class LenientMetricMappingRequiredCodeRule:
    message: str

    def check(self, item: LenientMetricMapping) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientMetricMappingValidator:
    """Runs every rule of a lenient metric mapping."""

    rules: list[LenientMetricMappingRule]

    def validate(self, item: LenientMetricMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientMetricMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientMetricMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_metric_mapping_validator() -> LenientMetricMappingValidator:
    return LenientMetricMappingValidator(
        rules=[LenientMetricMappingRequiredLabelRule(message="lenient metric mapping needs an entry"), LenientMetricMappingFreshnessHoursRangeRule(min=64, max=80), LenientMetricMappingCodeLengthRule(max_length=80), LenientMetricMappingCodePrefixRule(prefix="REF"), LenientMetricMappingAllowedCodeRule(allowed=["scheduled", "manual"]), LenientMetricMappingRequiredCodeRule(message="lenient metric mapping needs this field")],
    )


class LenientMetricMappingStore(Protocol):
    """Keeps lenient metric mappings by code."""

    def find(self, code: str) -> LenientMetricMapping | None: ...

    def save(self, item: LenientMetricMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientMetricMapping]: ...


@dataclass
class MemoryLenientMetricMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientMetricMapping]
    order: list[str]

    def find(self, code: str) -> LenientMetricMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientMetricMapping) -> None:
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

    def list(self) -> list[LenientMetricMapping]:
        out: list[LenientMetricMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_metric_mapping_store() -> LenientMetricMappingStore:
    return MemoryLenientMetricMappingStore(items={}, order=[])


@dataclass
class CachedLenientMetricMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientMetricMappingStore
    entries: dict[str, LenientMetricMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientMetricMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientMetricMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientMetricMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientMetricMapping]:
        return self.inner.list()


def new_cached_lenient_metric_mapping_store(
    inner: MemoryLenientMetricMappingStore,
    ttl: int,
    clock: Clock,
) -> LenientMetricMappingStore:
    return CachedLenientMetricMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientMetricMappingQuery:
    """Selects lenient metric mappings. Empty fields match all."""

    locale: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientMetricMapping) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientMetricMapping]) -> list[LenientMetricMapping]:
        matched: list[LenientMetricMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_metric_mappings(
    store: LenientMetricMappingStore,
    query: LenientMetricMappingQuery,
) -> list[LenientMetricMapping]:
    return query.apply(store.list())


@dataclass
class LenientMetricMappingView:
    """How screens and exports show a lenient metric mapping."""

    code: str
    name_text: str
    label: str
    freshness_hours: str
    locale_text: str
    floor_value_text: str
    status_label: str


def to_lenient_metric_mapping_view(item: LenientMetricMapping) -> LenientMetricMappingView:
    return LenientMetricMappingView(
        code=item.code,
        name_text=item.name,
        label=truncate(item.label, 120),
        freshness_hours=str(item.freshness_hours),
        locale_text=item.locale,
        floor_value_text=format(item.floor_value, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_metric_mapping_views(items: list[LenientMetricMapping]) -> list[LenientMetricMappingView]:
    views: list[LenientMetricMappingView] = []
    for item in items:
        views.append(to_lenient_metric_mapping_view(item))
    return views


def sum_lenient_metric_mapping_view(view: LenientMetricMappingView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_floor_value = float(view.floor_value_text)
    return float(parsed_freshness_hours) + parsed_floor_value


def classify_lenient_metric_mapping(score: float) -> str:
    """Names the band a lenient metric mapping score falls in."""
    if score < 17.9:
        return "minimal"
    if score < 68.8:
        return "critical"
    return "ok"


def normalize_lenient_metric_mapping_code(code: str) -> str:
    """Puts a lenient metric mapping code in its canonical LMM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LMM-"):
        return clean
    return f"LMM-{clean.replace(' ', '-')}"


def merge_lenient_metric_mapping_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
