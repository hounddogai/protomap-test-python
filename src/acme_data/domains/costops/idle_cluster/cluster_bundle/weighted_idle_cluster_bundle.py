"""Weighted idle cluster bundles: the record, its validation rules, stores, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedIdleClusterBundleStatus(StrEnum):
    """Where a weighted idle cluster bundle is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class WeightedIdleClusterBundle:
    """One weighted idle cluster bundle, with what the planners need to act on it."""

    code: str
    label: str
    expires_at: int
    ends_at: int
    unit: str
    priority: int
    threshold: float
    status: WeightedIdleClusterBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedIdleClusterBundleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: WeightedIdleClusterBundleStatus) -> bool:
        match self.status:
            case WeightedIdleClusterBundleStatus.NEW:
                match next_:
                    case WeightedIdleClusterBundleStatus.DONE:
                        return True
                return False
            case WeightedIdleClusterBundleStatus.QUEUED:
                match next_:
                    case WeightedIdleClusterBundleStatus.RUNNING | WeightedIdleClusterBundleStatus.DONE:
                        return True
                return False
            case WeightedIdleClusterBundleStatus.RUNNING:
                match next_:
                    case WeightedIdleClusterBundleStatus.DONE | WeightedIdleClusterBundleStatus.FAILED:
                        return True
                return False
            case WeightedIdleClusterBundleStatus.DONE:
                return next_ == WeightedIdleClusterBundleStatus.FAILED
        return False

    def move_to(self, next_: WeightedIdleClusterBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted idle cluster bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def net_load(self) -> float:
        return round(float(self.expires_at) - float(self.ends_at), 2)

    def copy(self) -> WeightedIdleClusterBundle:
        return WeightedIdleClusterBundle(
            code=self.code,
            label=self.label,
            expires_at=self.expires_at,
            ends_at=self.ends_at,
            unit=self.unit,
            priority=self.priority,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_weighted_idle_cluster_bundle(code: str, label: str) -> WeightedIdleClusterBundle:
    """Starts a weighted idle cluster bundle in status new."""
    return WeightedIdleClusterBundle(
        code=code,
        label=label,
        expires_at=0,
        ends_at=0,
        unit="",
        priority=0,
        threshold=0.0,
        status=WeightedIdleClusterBundleStatus.NEW,
    )


class WeightedIdleClusterBundleRule(Protocol):
    """A rule a weighted idle cluster bundle must pass. Check returns its problems, or none."""

    def check(self, item: WeightedIdleClusterBundle) -> list[str]: ...


@dataclass
class WeightedIdleClusterBundleCodePrefixRule:
    prefix: str

    def check(self, item: WeightedIdleClusterBundle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedIdleClusterBundleAllowedCodeRule:
    allowed: list[str]

    def check(self, item: WeightedIdleClusterBundle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is blocked"]
        return []


@dataclass
class WeightedIdleClusterBundleUnitLengthRule:
    max_length: int

    def check(self, item: WeightedIdleClusterBundle) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedIdleClusterBundleThresholdRangeRule:
    min: float
    max: float

    def check(self, item: WeightedIdleClusterBundle) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class WeightedIdleClusterBundleValidator:
    """Runs every rule of a weighted idle cluster bundle."""

    rules: list[WeightedIdleClusterBundleRule]

    def validate(self, item: WeightedIdleClusterBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedIdleClusterBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedIdleClusterBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_idle_cluster_bundle_validator() -> WeightedIdleClusterBundleValidator:
    return WeightedIdleClusterBundleValidator(
        rules=[WeightedIdleClusterBundleCodePrefixRule(prefix="X"), WeightedIdleClusterBundleAllowedCodeRule(allowed=["batched"]), WeightedIdleClusterBundleUnitLengthRule(max_length=255), WeightedIdleClusterBundleThresholdRangeRule(min=3.4, max=514.9)],
    )


class WeightedIdleClusterBundleStore(Protocol):
    """Keeps weighted idle cluster bundles by code."""

    def find(self, code: str) -> WeightedIdleClusterBundle | None: ...

    def save(self, item: WeightedIdleClusterBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedIdleClusterBundle]: ...


@dataclass
class MemoryWeightedIdleClusterBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedIdleClusterBundle]
    order: list[str]

    def find(self, code: str) -> WeightedIdleClusterBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedIdleClusterBundle) -> None:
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

    def list(self) -> list[WeightedIdleClusterBundle]:
        out: list[WeightedIdleClusterBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_idle_cluster_bundle_store() -> WeightedIdleClusterBundleStore:
    return MemoryWeightedIdleClusterBundleStore(items={}, order=[])


@dataclass
class CachedWeightedIdleClusterBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedIdleClusterBundleStore
    entries: dict[str, WeightedIdleClusterBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedIdleClusterBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedIdleClusterBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedIdleClusterBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedIdleClusterBundle]:
        return self.inner.list()


def new_cached_weighted_idle_cluster_bundle_store(
    inner: MemoryWeightedIdleClusterBundleStore,
    ttl: int,
    clock: Clock,
) -> WeightedIdleClusterBundleStore:
    return CachedWeightedIdleClusterBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedIdleClusterBundleQuery:
    """Selects weighted idle cluster bundles. Empty fields match all."""

    unit: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedIdleClusterBundle) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedIdleClusterBundle]) -> list[WeightedIdleClusterBundle]:
        matched: list[WeightedIdleClusterBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_idle_cluster_bundles(
    store: WeightedIdleClusterBundleStore,
    query: WeightedIdleClusterBundleQuery,
) -> list[WeightedIdleClusterBundle]:
    return query.apply(store.list())


@dataclass
class WeightedIdleClusterBundleView:
    """How screens and exports show a weighted idle cluster bundle."""

    code_text: str
    label_text: str
    expires_at: str
    ends_at: str
    unit: str
    priority: str
    threshold_text: str
    status_label: str


def to_weighted_idle_cluster_bundle_view(item: WeightedIdleClusterBundle) -> WeightedIdleClusterBundleView:
    return WeightedIdleClusterBundleView(
        code_text=truncate(item.code, 80),
        label_text=item.label,
        expires_at=str(item.expires_at),
        ends_at=str(item.ends_at),
        unit=item.unit,
        priority=str(item.priority),
        threshold_text=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_idle_cluster_bundle_views(
    items: list[WeightedIdleClusterBundle],
) -> list[WeightedIdleClusterBundleView]:
    views: list[WeightedIdleClusterBundleView] = []
    for item in items:
        views.append(to_weighted_idle_cluster_bundle_view(item))
    return views


def sum_weighted_idle_cluster_bundle_view(view: WeightedIdleClusterBundleView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_ends_at = int(view.ends_at)
    parsed_priority = int(view.priority)
    return float(parsed_expires_at) + float(parsed_ends_at) + float(parsed_priority)


@dataclass
class WeightedIdleClusterBundleReport:
    """Totals of weighted idle cluster bundles by unit."""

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


def build_weighted_idle_cluster_bundle_report(
    title: str,
    items: list[WeightedIdleClusterBundle],
    clock: Clock,
) -> WeightedIdleClusterBundleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_load()
        counts[key] = counts.get(key, 0) + 1
    return WeightedIdleClusterBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class WeightedIdleClusterBundleManager:
    """Moves weighted idle cluster bundles through their life cycle and keeps a journal of what it did."""

    store: WeightedIdleClusterBundleStore
    validator: WeightedIdleClusterBundleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted idle cluster bundle {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedIdleClusterBundleStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted idle cluster bundle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedIdleClusterBundleStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_weighted_idle_cluster_bundle_manager(
    store: WeightedIdleClusterBundleStore,
    clock: Clock,
) -> WeightedIdleClusterBundleManager:
    return WeightedIdleClusterBundleManager(
        store=store,
        validator=default_weighted_idle_cluster_bundle_validator(),
        clock=clock,
        journal=[],
    )


def classify_weighted_idle_cluster_bundle(score: float) -> str:
    """Names the band a weighted idle cluster bundle score falls in."""
    if score < 25.9:
        return "medium"
    if score < 91.4:
        return "critical"
    return "watch"


def merge_weighted_idle_cluster_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_weighted_idle_cluster_bundle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-idle-cluster-bundle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def weighted_idle_cluster_bundle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600
