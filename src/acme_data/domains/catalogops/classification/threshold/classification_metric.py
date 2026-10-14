"""Classification metrics: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ClassificationMetricStatus(StrEnum):
    """Where a classification metric is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ClassificationMetric:
    """One classification metric, with what the planners need to act on it."""

    code: str
    label: str
    job_id: str
    pinned: bool
    country: str
    currency: str
    retries: int
    maximum: float
    revision: int
    checksum: str
    null_ratio: float
    status: ClassificationMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ClassificationMetricStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ClassificationMetricStatus) -> bool:
        match self.status:
            case ClassificationMetricStatus.REQUESTED:
                match next_:
                    case ClassificationMetricStatus.GRANTED:
                        return True
                return False
            case ClassificationMetricStatus.GRANTED:
                match next_:
                    case ClassificationMetricStatus.REVOKED | ClassificationMetricStatus.EXPIRED:
                        return True
                return False
            case ClassificationMetricStatus.REVOKED:
                return next_ == ClassificationMetricStatus.EXPIRED
        return False

    def move_to(self, next_: ClassificationMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"classification metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_value(self) -> float:
        return round(float(self.retries) + self.maximum, 2)

    def copy(self) -> ClassificationMetric:
        return ClassificationMetric(
            code=self.code,
            label=self.label,
            job_id=self.job_id,
            pinned=self.pinned,
            country=self.country,
            currency=self.currency,
            retries=self.retries,
            maximum=self.maximum,
            revision=self.revision,
            checksum=self.checksum,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_classification_metric(code: str, label: str) -> ClassificationMetric:
    """Starts a classification metric in status requested."""
    return ClassificationMetric(
        code=code,
        label=label,
        job_id="",
        pinned=False,
        country="",
        currency="",
        retries=0,
        maximum=0.0,
        revision=0,
        checksum="",
        null_ratio=0.0,
        status=ClassificationMetricStatus.REQUESTED,
    )


class ClassificationMetricRule(Protocol):
    """A rule a classification metric must pass. Check returns its problems, or none."""

    def check(self, item: ClassificationMetric) -> list[str]: ...


@dataclass
class ClassificationMetricLabelLengthRule:
    max_length: int

    def check(self, item: ClassificationMetric) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ClassificationMetricNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: ClassificationMetric) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ClassificationMetricAllowedJobIdRule:
    allowed: list[str]

    def check(self, item: ClassificationMetric) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.job_id) in self.allowed:
            return [f"job id {item.job_id} is expired"]
        return []


@dataclass
class ClassificationMetricCountryLengthRule:
    max_length: int

    def check(self, item: ClassificationMetric) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ClassificationMetricMaximumRangeRule:
    min: float
    max: float

    def check(self, item: ClassificationMetric) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ClassificationMetricJobIdLengthRule:
    max_length: int

    def check(self, item: ClassificationMetric) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ClassificationMetricValidator:
    """Runs every rule of a classification metric."""

    rules: list[ClassificationMetricRule]

    def validate(self, item: ClassificationMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ClassificationMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ClassificationMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_classification_metric_validator() -> ClassificationMetricValidator:
    return ClassificationMetricValidator(
        rules=[ClassificationMetricLabelLengthRule(max_length=80), ClassificationMetricNullRatioRangeRule(min=5.2, max=3131.0), ClassificationMetricAllowedJobIdRule(allowed=[]), ClassificationMetricCountryLengthRule(max_length=16), ClassificationMetricMaximumRangeRule(min=5.7, max=4489.3), ClassificationMetricJobIdLengthRule(max_length=255)],
    )


class ClassificationMetricStore(Protocol):
    """Keeps classification metrics by code."""

    def find(self, code: str) -> ClassificationMetric | None: ...

    def save(self, item: ClassificationMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ClassificationMetric]: ...


@dataclass
class MemoryClassificationMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ClassificationMetric]
    order: list[str]

    def find(self, code: str) -> ClassificationMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ClassificationMetric) -> None:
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

    def list(self) -> list[ClassificationMetric]:
        out: list[ClassificationMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_classification_metric_store() -> ClassificationMetricStore:
    return MemoryClassificationMetricStore(items={}, order=[])


@dataclass
class CachedClassificationMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryClassificationMetricStore
    entries: dict[str, ClassificationMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ClassificationMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ClassificationMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ClassificationMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ClassificationMetric]:
        return self.inner.list()


def new_cached_classification_metric_store(
    inner: MemoryClassificationMetricStore,
    ttl: int,
    clock: Clock,
) -> ClassificationMetricStore:
    return CachedClassificationMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ClassificationMetricQuery:
    """Selects classification metrics. Empty fields match all."""

    country: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: ClassificationMetric) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ClassificationMetric]) -> list[ClassificationMetric]:
        matched: list[ClassificationMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_classification_metrics(
    store: ClassificationMetricStore,
    query: ClassificationMetricQuery,
) -> list[ClassificationMetric]:
    return query.apply(store.list())


@dataclass
class ClassificationMetricService:
    """Moves classification metrics through their life cycle and keeps a journal of what it did."""

    store: ClassificationMetricStore
    validator: ClassificationMetricValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"classification metric {code} not found")
        self.validator.require_valid(item)
        item.move_to(ClassificationMetricStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"classification metric {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ClassificationMetricStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_classification_metric_service(
    store: ClassificationMetricStore,
    clock: Clock,
) -> ClassificationMetricService:
    return ClassificationMetricService(
        store=store,
        validator=default_classification_metric_validator(),
        clock=clock,
        journal=[],
    )


def classification_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 79042.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 79042.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_classification_metric() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("classification-metric")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_classification_metric(score: float) -> str:
    """Names the band a classification metric score falls in."""
    if score < 6.3:
        return "high"
    if score < 43.3:
        return "low"
    if score < 91.2:
        return "medium"
    return "watch"
