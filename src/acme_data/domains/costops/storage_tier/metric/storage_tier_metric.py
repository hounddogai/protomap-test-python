"""Storage tier metrics: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class StorageTierMetricStatus(StrEnum):
    """Where a storage tier metric is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class StorageTierMetric:
    """The record of a storage tier metric and its current status."""

    code: str
    title: str
    version: int
    rate: float
    reviewer: str
    region: str
    status: StorageTierMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StorageTierMetricStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: StorageTierMetricStatus) -> bool:
        match self.status:
            case StorageTierMetricStatus.CREATED:
                match next_:
                    case StorageTierMetricStatus.PUBLISHED | StorageTierMetricStatus.RETIRED:
                        return True
                return False
            case StorageTierMetricStatus.VALIDATED:
                match next_:
                    case StorageTierMetricStatus.PUBLISHED | StorageTierMetricStatus.RETIRED:
                        return True
                return False
            case StorageTierMetricStatus.PUBLISHED:
                match next_:
                    case StorageTierMetricStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: StorageTierMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"storage tier metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def net_total(self) -> float:
        return round(float(self.version) + self.rate, 2)

    def copy(self) -> StorageTierMetric:
        return StorageTierMetric(
            code=self.code,
            title=self.title,
            version=self.version,
            rate=self.rate,
            reviewer=self.reviewer,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_storage_tier_metric(code: str, title: str) -> StorageTierMetric:
    """Starts a storage tier metric in status created."""
    return StorageTierMetric(
        code=code,
        title=title,
        version=0,
        rate=0.0,
        reviewer="",
        region="",
        status=StorageTierMetricStatus.CREATED,
    )


class StorageTierMetricRule(Protocol):
    """A rule a storage tier metric must pass. Check returns its problems, or none."""

    def check(self, item: StorageTierMetric) -> list[str]: ...


@dataclass
class StorageTierMetricRequiredRegionRule:
    message: str

    def check(self, item: StorageTierMetric) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class StorageTierMetricReviewerLengthRule:
    max_length: int

    def check(self, item: StorageTierMetric) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StorageTierMetricCodePrefixRule:
    prefix: str

    def check(self, item: StorageTierMetric) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StorageTierMetricRateRangeRule:
    min: float
    max: float

    def check(self, item: StorageTierMetric) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StorageTierMetricRequiredCodeRule:
    message: str

    def check(self, item: StorageTierMetric) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StorageTierMetricRequiredTitleRule:
    message: str

    def check(self, item: StorageTierMetric) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class StorageTierMetricValidator:
    """Runs every rule of a storage tier metric."""

    rules: list[StorageTierMetricRule]

    def validate(self, item: StorageTierMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StorageTierMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StorageTierMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_storage_tier_metric_validator() -> StorageTierMetricValidator:
    return StorageTierMetricValidator(
        rules=[StorageTierMetricRequiredRegionRule(message="storage tier metric needs an entry"), StorageTierMetricReviewerLengthRule(max_length=1000), StorageTierMetricCodePrefixRule(prefix="Q"), StorageTierMetricRateRangeRule(min=0.9, max=1203.6), StorageTierMetricRequiredCodeRule(message="storage tier metric needs a value"), StorageTierMetricRequiredTitleRule(message="storage tier metric needs a value")],
    )


class StorageTierMetricStore(Protocol):
    """Keeps storage tier metrics by code."""

    def find(self, code: str) -> StorageTierMetric | None: ...

    def save(self, item: StorageTierMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StorageTierMetric]: ...


@dataclass
class MemoryStorageTierMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StorageTierMetric]
    order: list[str]

    def find(self, code: str) -> StorageTierMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StorageTierMetric) -> None:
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

    def list(self) -> list[StorageTierMetric]:
        out: list[StorageTierMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_storage_tier_metric_store() -> StorageTierMetricStore:
    return MemoryStorageTierMetricStore(items={}, order=[])


@dataclass
class CachedStorageTierMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStorageTierMetricStore
    entries: dict[str, StorageTierMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StorageTierMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StorageTierMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StorageTierMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StorageTierMetric]:
        return self.inner.list()


def new_cached_storage_tier_metric_store(
    inner: MemoryStorageTierMetricStore,
    ttl: int,
    clock: Clock,
) -> StorageTierMetricStore:
    return CachedStorageTierMetricStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StorageTierMetricQuery:
    """Selects storage tier metrics. Empty fields match all."""

    region: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: StorageTierMetric) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StorageTierMetric]) -> list[StorageTierMetric]:
        matched: list[StorageTierMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_storage_tier_metrics(
    store: StorageTierMetricStore,
    query: StorageTierMetricQuery,
) -> list[StorageTierMetric]:
    return query.apply(store.list())


@dataclass
class StorageTierMetricView:
    """How screens and exports show a storage tier metric."""

    code: str
    title: str
    version: str
    rate: str
    reviewer_text: str
    region: str
    status_label: str


def to_storage_tier_metric_view(item: StorageTierMetric) -> StorageTierMetricView:
    return StorageTierMetricView(
        code=item.code,
        title=truncate(item.title, 40),
        version=str(item.version),
        rate=format(item.rate, ".2f"),
        reviewer_text=item.reviewer,
        region=item.region,
        status_label=f"{item.status}".upper(),
    )


def to_storage_tier_metric_views(items: list[StorageTierMetric]) -> list[StorageTierMetricView]:
    views: list[StorageTierMetricView] = []
    for item in items:
        views.append(to_storage_tier_metric_view(item))
    return views


def sum_storage_tier_metric_view(view: StorageTierMetricView) -> float:
    parsed_version = int(view.version)
    parsed_rate = float(view.rate)
    return float(parsed_version) + parsed_rate


@dataclass
class StorageTierMetricManager:
    """Moves storage tier metrics through their life cycle and keeps a journal of what it did."""

    store: StorageTierMetricStore
    validator: StorageTierMetricValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"storage tier metric {code} not found")
        self.validator.require_valid(item)
        item.move_to(StorageTierMetricStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"storage tier metric {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StorageTierMetricStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_storage_tier_metric_manager(store: StorageTierMetricStore, clock: Clock) -> StorageTierMetricManager:
    return StorageTierMetricManager(
        store=store,
        validator=default_storage_tier_metric_validator(),
        clock=clock,
        journal=[],
    )


def merge_storage_tier_metric_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_storage_tier_metric_code(code: str) -> str:
    """Puts a storage tier metric code in its canonical STM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("STM-"):
        return clean
    return f"STM-{clean.replace(' ', '-')}"


def probe_storage_tier_metric() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("storage-tier-metric")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def storage_tier_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 87522.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 87522.0:
            break
        spent += amount
        accepted += 1
    return accepted
