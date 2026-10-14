"""Metric quotas: the record, its validation rules, stores, workflow, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.metric.bundle.metric_audit import normalize_metric_audit_code
from acme_data.domains.experimentation.metric.bundle.strict_metric_profile import StrictMetricProfile
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class MetricQuotaStatus(StrEnum):
    """Where a metric quota is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class MetricQuota:
    """One metric quota, with what the planners need to act on it."""

    code: str
    title: str
    priority: int
    retries: int
    tags: list[str]
    score: float
    status: MetricQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MetricQuotaStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: MetricQuotaStatus) -> bool:
        match self.status:
            case MetricQuotaStatus.CREATED:
                return next_ == MetricQuotaStatus.RETIRED
            case MetricQuotaStatus.VALIDATED:
                match next_:
                    case MetricQuotaStatus.PUBLISHED | MetricQuotaStatus.RETIRED:
                        return True
                return False
            case MetricQuotaStatus.PUBLISHED:
                match next_:
                    case MetricQuotaStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: MetricQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"metric quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_exposure(self) -> float:
        return round(float(self.retries) - self.score, 2)

    def copy(self) -> MetricQuota:
        return MetricQuota(
            code=self.code,
            title=self.title,
            priority=self.priority,
            retries=self.retries,
            tags=self.tags,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_metric_quota(code: str, title: str) -> MetricQuota:
    """Starts a metric quota in status created."""
    return MetricQuota(
        code=code,
        title=title,
        priority=0,
        retries=0,
        tags=[],
        score=0.0,
        status=MetricQuotaStatus.CREATED,
    )


class MetricQuotaRule(Protocol):
    """A rule a metric quota must pass. Check returns its problems, or none."""

    def check(self, item: MetricQuota) -> list[str]: ...


@dataclass
class MetricQuotaCodePrefixRule:
    prefix: str

    def check(self, item: MetricQuota) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class MetricQuotaPriorityRangeRule:
    min: int
    max: int

    def check(self, item: MetricQuota) -> list[str]:
        value = item.priority
        problems: list[str] = []
        if value < self.min:
            problems.append(f"priority {value} is below {self.min}")
        if value > self.max:
            problems.append(f"priority {value} is above {self.max}")
        return problems


@dataclass
class MetricQuotaRequiredCodeRule:
    message: str

    def check(self, item: MetricQuota) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class MetricQuotaValidator:
    """Runs every rule of a metric quota."""

    rules: list[MetricQuotaRule]

    def validate(self, item: MetricQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MetricQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MetricQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_metric_quota_validator() -> MetricQuotaValidator:
    return MetricQuotaValidator(
        rules=[MetricQuotaCodePrefixRule(prefix="ACM"), MetricQuotaPriorityRangeRule(min=32, max=1000), MetricQuotaRequiredCodeRule(message="metric quota needs an entry")],
    )


class MetricQuotaStore(Protocol):
    """Keeps metric quotas by code."""

    def find(self, code: str) -> MetricQuota | None: ...

    def save(self, item: MetricQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MetricQuota]: ...


@dataclass
class MemoryMetricQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MetricQuota]
    order: list[str]

    def find(self, code: str) -> MetricQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MetricQuota) -> None:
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

    def list(self) -> list[MetricQuota]:
        out: list[MetricQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_metric_quota_store() -> MetricQuotaStore:
    return MemoryMetricQuotaStore(items={}, order=[])


@dataclass
class CachedMetricQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMetricQuotaStore
    entries: dict[str, MetricQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MetricQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MetricQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MetricQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MetricQuota]:
        return self.inner.list()


def new_cached_metric_quota_store(inner: MemoryMetricQuotaStore, ttl: int, clock: Clock) -> MetricQuotaStore:
    return CachedMetricQuotaStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MetricQuotaQuery:
    """Selects metric quotas. Empty fields match all."""

    title: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: MetricQuota) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MetricQuota]) -> list[MetricQuota]:
        matched: list[MetricQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_metric_quotas(store: MetricQuotaStore, query: MetricQuotaQuery) -> list[MetricQuota]:
    return query.apply(store.list())


@dataclass
class MetricQuotaDesk:
    """Moves metric quotas through their life cycle and keeps a journal of what it did."""

    store: MetricQuotaStore
    validator: MetricQuotaValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(MetricQuotaStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MetricQuotaStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_metric_quota_desk(store: MetricQuotaStore, clock: Clock) -> MetricQuotaDesk:
    return MetricQuotaDesk(store=store, validator=default_metric_quota_validator(), clock=clock, journal=[])


def metric_quota_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.73
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_metric_quota(score: float) -> str:
    """Names the band a metric quota score falls in."""
    if score < 66.7:
        return "watch"
    if score < 86.1:
        return "ok"
    return "elevated"


def summarize_strict_metric_profiles_for_quota(items: list[StrictMetricProfile]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_metric_quotas_from_profile(items: list[StrictMetricProfile]) -> list[MetricQuota]:
    out: list[MetricQuota] = []
    for item in items:
        derived = new_metric_quota(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def estimate_metric_quota(item: MetricQuota) -> str:
    return normalize_metric_audit_code(item.code)
