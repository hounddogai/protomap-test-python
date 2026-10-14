"""Check run metrics: the record, its validation rules, stores, workflow, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.profile.rollup.profile_rollup import ProfileRollup
from acme_data.domains.quality.profile.rollup.profile_rule import profile_rule_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class CheckRunMetricStatus(StrEnum):
    """Where a check run metric is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class CheckRunMetric:
    """A check run metric as the check run team keeps it."""

    code: str
    title: str
    updated_at: int
    revision: int
    archived: bool
    minimum: float
    status: CheckRunMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CheckRunMetricStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: CheckRunMetricStatus) -> bool:
        match self.status:
            case CheckRunMetricStatus.PLANNED:
                return next_ == CheckRunMetricStatus.SCHEDULED or next_ == CheckRunMetricStatus.COMPLETED
            case CheckRunMetricStatus.SCHEDULED:
                return next_ == CheckRunMetricStatus.IN_PROGRESS or next_ == CheckRunMetricStatus.COMPLETED
            case CheckRunMetricStatus.IN_PROGRESS:
                match next_:
                    case CheckRunMetricStatus.COMPLETED:
                        return True
                return False
            case CheckRunMetricStatus.COMPLETED:
                return next_ == CheckRunMetricStatus.CANCELLED
        return False

    def move_to(self, next_: CheckRunMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"check run metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{'check run metric'} {self.code}"

    def effective_exposure(self) -> float:
        return round(self.minimum - float(self.updated_at), 2)

    def copy(self) -> CheckRunMetric:
        return CheckRunMetric(
            code=self.code,
            title=self.title,
            updated_at=self.updated_at,
            revision=self.revision,
            archived=self.archived,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_check_run_metric(code: str, title: str) -> CheckRunMetric:
    """Starts a check run metric in status planned."""
    return CheckRunMetric(
        code=code,
        title=title,
        updated_at=0,
        revision=0,
        archived=False,
        minimum=0.0,
        status=CheckRunMetricStatus.PLANNED,
    )


class CheckRunMetricRule(Protocol):
    """A rule a check run metric must pass. Check returns its problems, or none."""

    def check(self, item: CheckRunMetric) -> list[str]: ...


@dataclass
class CheckRunMetricRequiredCodeRule:
    message: str

    def check(self, item: CheckRunMetric) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CheckRunMetricRevisionRangeRule:
    min: int
    max: int

    def check(self, item: CheckRunMetric) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class CheckRunMetricTitleLengthRule:
    max_length: int

    def check(self, item: CheckRunMetric) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CheckRunMetricRequiredTitleRule:
    message: str

    def check(self, item: CheckRunMetric) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class CheckRunMetricValidator:
    """Runs every rule of a check run metric."""

    rules: list[CheckRunMetricRule]

    def validate(self, item: CheckRunMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CheckRunMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CheckRunMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_check_run_metric_validator() -> CheckRunMetricValidator:
    return CheckRunMetricValidator(
        rules=[CheckRunMetricRequiredCodeRule(message="check run metric needs an entry"), CheckRunMetricRevisionRangeRule(min=32, max=3600), CheckRunMetricTitleLengthRule(max_length=1000), CheckRunMetricRequiredTitleRule(message="check run metric needs this field")],
    )


class CheckRunMetricStore(Protocol):
    """Keeps check run metrics by code."""

    def find(self, code: str) -> CheckRunMetric | None: ...

    def save(self, item: CheckRunMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CheckRunMetric]: ...


@dataclass
class MemoryCheckRunMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CheckRunMetric]
    order: list[str]

    def find(self, code: str) -> CheckRunMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CheckRunMetric) -> None:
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

    def list(self) -> list[CheckRunMetric]:
        out: list[CheckRunMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_check_run_metric_store() -> CheckRunMetricStore:
    return MemoryCheckRunMetricStore(items={}, order=[])


@dataclass
class CachedCheckRunMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCheckRunMetricStore
    entries: dict[str, CheckRunMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CheckRunMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CheckRunMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CheckRunMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CheckRunMetric]:
        return self.inner.list()


def new_cached_check_run_metric_store(
    inner: MemoryCheckRunMetricStore,
    ttl: int,
    clock: Clock,
) -> CheckRunMetricStore:
    return CachedCheckRunMetricStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CheckRunMetricQuery:
    """Selects check run metrics. Empty fields match all."""

    title: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: CheckRunMetric) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CheckRunMetric]) -> list[CheckRunMetric]:
        matched: list[CheckRunMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_check_run_metrics(store: CheckRunMetricStore, query: CheckRunMetricQuery) -> list[CheckRunMetric]:
    return query.apply(store.list())


@dataclass
class CheckRunMetricCoordinator:
    """Moves check run metrics through their life cycle and keeps a journal of what it did."""

    store: CheckRunMetricStore
    validator: CheckRunMetricValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"check run metric {code} not found")
        self.validator.require_valid(item)
        item.move_to(CheckRunMetricStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"check run metric {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CheckRunMetricStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_check_run_metric_coordinator(store: CheckRunMetricStore, clock: Clock) -> CheckRunMetricCoordinator:
    return CheckRunMetricCoordinator(
        store=store,
        validator=default_check_run_metric_validator(),
        clock=clock,
        journal=[],
    )


def check_run_metric_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def probe_check_run_metric() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("check-run-metric")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_check_run_metric_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def check_run_metric_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_profile_rollups_for_metric(items: list[ProfileRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_check_run_metrics_from_rollup(items: list[ProfileRollup]) -> list[CheckRunMetric]:
    out: list[CheckRunMetric] = []
    for item in items:
        derived = new_check_run_metric(item.code + "-draft", item.label())
        out.append(derived)
    return out


def merge_check_run_metric(item: CheckRunMetric) -> float:
    return profile_rule_weight(4, True)
