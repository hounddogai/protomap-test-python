"""Weighted parameter bundles: the record, its validation rules, stores, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.parameter.window.global_parameter_threshold import (
    classify_global_parameter_threshold,
)
from acme_data.domains.notebooks.parameter.window.parameter_segment import ParameterSegment
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class WeightedParameterBundleStatus(StrEnum):
    """Where a weighted parameter bundle is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class WeightedParameterBundle:
    """One weighted parameter bundle, with what the planners need to act on it."""

    code: str
    title: str
    unit: str
    archived: bool
    version: int
    row_count: int
    column: str
    partition: str
    status: WeightedParameterBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedParameterBundleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: WeightedParameterBundleStatus) -> bool:
        match self.status:
            case WeightedParameterBundleStatus.NEW:
                match next_:
                    case WeightedParameterBundleStatus.QUEUED | WeightedParameterBundleStatus.FAILED:
                        return True
                return False
            case WeightedParameterBundleStatus.QUEUED:
                return next_ == WeightedParameterBundleStatus.DONE or next_ == WeightedParameterBundleStatus.FAILED
            case WeightedParameterBundleStatus.RUNNING:
                match next_:
                    case WeightedParameterBundleStatus.FAILED:
                        return True
                return False
            case WeightedParameterBundleStatus.DONE:
                match next_:
                    case WeightedParameterBundleStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedParameterBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted parameter bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def weighted_total(self) -> float:
        return round(float(self.version) * float(self.row_count), 2)

    def copy(self) -> WeightedParameterBundle:
        return WeightedParameterBundle(
            code=self.code,
            title=self.title,
            unit=self.unit,
            archived=self.archived,
            version=self.version,
            row_count=self.row_count,
            column=self.column,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_weighted_parameter_bundle(code: str, title: str) -> WeightedParameterBundle:
    """Starts a weighted parameter bundle in status new."""
    return WeightedParameterBundle(
        code=code,
        title=title,
        unit="",
        archived=False,
        version=0,
        row_count=0,
        column="",
        partition="",
        status=WeightedParameterBundleStatus.NEW,
    )


class WeightedParameterBundleRule(Protocol):
    """A rule a weighted parameter bundle must pass. Check returns its problems, or none."""

    def check(self, item: WeightedParameterBundle) -> list[str]: ...


@dataclass
class WeightedParameterBundleTitleLengthRule:
    max_length: int

    def check(self, item: WeightedParameterBundle) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedParameterBundleRequiredUnitRule:
    message: str

    def check(self, item: WeightedParameterBundle) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedParameterBundleCodeLengthRule:
    max_length: int

    def check(self, item: WeightedParameterBundle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedParameterBundleRowCountRangeRule:
    min: int
    max: int

    def check(self, item: WeightedParameterBundle) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class WeightedParameterBundleCodePrefixRule:
    prefix: str

    def check(self, item: WeightedParameterBundle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedParameterBundleRequiredColumnRule:
    message: str

    def check(self, item: WeightedParameterBundle) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedParameterBundleValidator:
    """Runs every rule of a weighted parameter bundle."""

    rules: list[WeightedParameterBundleRule]

    def validate(self, item: WeightedParameterBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedParameterBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedParameterBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_parameter_bundle_validator() -> WeightedParameterBundleValidator:
    return WeightedParameterBundleValidator(
        rules=[WeightedParameterBundleTitleLengthRule(max_length=3600), WeightedParameterBundleRequiredUnitRule(message="weighted parameter bundle needs a value"), WeightedParameterBundleCodeLengthRule(max_length=120), WeightedParameterBundleRowCountRangeRule(min=80, max=80), WeightedParameterBundleCodePrefixRule(prefix="Q"), WeightedParameterBundleRequiredColumnRule(message="weighted parameter bundle needs an entry")],
    )


class WeightedParameterBundleStore(Protocol):
    """Keeps weighted parameter bundles by code."""

    def find(self, code: str) -> WeightedParameterBundle | None: ...

    def save(self, item: WeightedParameterBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedParameterBundle]: ...


@dataclass
class MemoryWeightedParameterBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedParameterBundle]
    order: list[str]

    def find(self, code: str) -> WeightedParameterBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedParameterBundle) -> None:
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

    def list(self) -> list[WeightedParameterBundle]:
        out: list[WeightedParameterBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_parameter_bundle_store() -> WeightedParameterBundleStore:
    return MemoryWeightedParameterBundleStore(items={}, order=[])


@dataclass
class CachedWeightedParameterBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedParameterBundleStore
    entries: dict[str, WeightedParameterBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedParameterBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedParameterBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedParameterBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedParameterBundle]:
        return self.inner.list()


def new_cached_weighted_parameter_bundle_store(
    inner: MemoryWeightedParameterBundleStore,
    ttl: int,
    clock: Clock,
) -> WeightedParameterBundleStore:
    return CachedWeightedParameterBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedParameterBundleQuery:
    """Selects weighted parameter bundles. Empty fields match all."""

    unit: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedParameterBundle) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedParameterBundle]) -> list[WeightedParameterBundle]:
        matched: list[WeightedParameterBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_parameter_bundles(
    store: WeightedParameterBundleStore,
    query: WeightedParameterBundleQuery,
) -> list[WeightedParameterBundle]:
    return query.apply(store.list())


def classify_weighted_parameter_bundle(score: float) -> str:
    """Names the band a weighted parameter bundle score falls in."""
    if score < 6.7:
        return "minimal"
    if score < 59.5:
        return "watch"
    if score < 64.4:
        return "low"
    return "ok"


def probe_weighted_parameter_bundle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-parameter-bundle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_weighted_parameter_bundle_code(code: str) -> str:
    """Puts a weighted parameter bundle code in its canonical WPB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WPB-"):
        return clean
    return f"WPB-{clean.replace(' ', '-')}"


def summarize_parameter_segments_for_bundle(items: list[ParameterSegment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_weighted_parameter_bundles_from_segment(items: list[ParameterSegment]) -> list[WeightedParameterBundle]:
    out: list[WeightedParameterBundle] = []
    for item in items:
        derived = new_weighted_parameter_bundle(item.code + "-plan", item.label())
        out.append(derived)
    return out


def resolve_weighted_parameter_bundle(item: WeightedParameterBundle) -> str:
    return classify_global_parameter_threshold(item.weighted_total())
