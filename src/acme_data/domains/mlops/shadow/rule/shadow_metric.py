"""Shadow metrics: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize, truncate


class ShadowMetricStatus(StrEnum):
    """Where a shadow metric is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ShadowMetric:
    """A shadow metric as the shadow team keeps it."""

    code: str
    title: str
    feature_name: str
    sample_rate: float
    contact_email: str
    capacity: int
    status: ShadowMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ShadowMetricStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ShadowMetricStatus) -> bool:
        match self.status:
            case ShadowMetricStatus.IDLE:
                return next_ == ShadowMetricStatus.STOPPED
            case ShadowMetricStatus.WARMING:
                match next_:
                    case ShadowMetricStatus.DRAINING | ShadowMetricStatus.STOPPED:
                        return True
                return False
            case ShadowMetricStatus.READY:
                return next_ == ShadowMetricStatus.STOPPED
            case ShadowMetricStatus.DRAINING:
                return next_ == ShadowMetricStatus.STOPPED
        return False

    def move_to(self, next_: ShadowMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"shadow metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_value(self) -> float:
        return round(self.sample_rate - float(self.capacity), 2)

    def copy(self) -> ShadowMetric:
        return ShadowMetric(
            code=self.code,
            title=self.title,
            feature_name=self.feature_name,
            sample_rate=self.sample_rate,
            contact_email=self.contact_email,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_shadow_metric(code: str, title: str) -> ShadowMetric:
    """Starts a shadow metric in status idle."""
    return ShadowMetric(
        code=code,
        title=title,
        feature_name="",
        sample_rate=0.0,
        contact_email="",
        capacity=0,
        status=ShadowMetricStatus.IDLE,
    )


class ShadowMetricRule(Protocol):
    """A rule a shadow metric must pass. Check returns its problems, or none."""

    def check(self, item: ShadowMetric) -> list[str]: ...


@dataclass
class ShadowMetricRequiredFeatureNameRule:
    message: str

    def check(self, item: ShadowMetric) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class ShadowMetricCodeLengthRule:
    max_length: int

    def check(self, item: ShadowMetric) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ShadowMetricAllowedTitleRule:
    allowed: list[str]

    def check(self, item: ShadowMetric) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is missing"]
        return []


@dataclass
class ShadowMetricRequiredCodeRule:
    message: str

    def check(self, item: ShadowMetric) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ShadowMetricFeatureNameLengthRule:
    max_length: int

    def check(self, item: ShadowMetric) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ShadowMetricSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: ShadowMetric) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ShadowMetricValidator:
    """Runs every rule of a shadow metric."""

    rules: list[ShadowMetricRule]

    def validate(self, item: ShadowMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ShadowMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ShadowMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_shadow_metric_validator() -> ShadowMetricValidator:
    return ShadowMetricValidator(
        rules=[ShadowMetricRequiredFeatureNameRule(message="shadow metric needs a value"), ShadowMetricCodeLengthRule(max_length=32), ShadowMetricAllowedTitleRule(allowed=[]), ShadowMetricRequiredCodeRule(message="shadow metric needs this field"), ShadowMetricFeatureNameLengthRule(max_length=3600), ShadowMetricSampleRateRangeRule(min=6.8, max=2230.8)],
    )


class ShadowMetricStore(Protocol):
    """Keeps shadow metrics by code."""

    def find(self, code: str) -> ShadowMetric | None: ...

    def save(self, item: ShadowMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ShadowMetric]: ...


@dataclass
class MemoryShadowMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ShadowMetric]
    order: list[str]

    def find(self, code: str) -> ShadowMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ShadowMetric) -> None:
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

    def list(self) -> list[ShadowMetric]:
        out: list[ShadowMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_shadow_metric_store() -> ShadowMetricStore:
    return MemoryShadowMetricStore(items={}, order=[])


@dataclass
class CachedShadowMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryShadowMetricStore
    entries: dict[str, ShadowMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ShadowMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ShadowMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ShadowMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ShadowMetric]:
        return self.inner.list()


def new_cached_shadow_metric_store(inner: MemoryShadowMetricStore, ttl: int, clock: Clock) -> ShadowMetricStore:
    return CachedShadowMetricStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ShadowMetricQuery:
    """Selects shadow metrics. Empty fields match all."""

    title: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: ShadowMetric) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ShadowMetric]) -> list[ShadowMetric]:
        matched: list[ShadowMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_shadow_metrics(store: ShadowMetricStore, query: ShadowMetricQuery) -> list[ShadowMetric]:
    return query.apply(store.list())


@dataclass
class ShadowMetricView:
    """How screens and exports show a shadow metric."""

    code_text: str
    title_text: str
    feature_name: str
    sample_rate: str
    contact_email_text: str
    capacity_text: str
    status_label: str


def to_shadow_metric_view(item: ShadowMetric) -> ShadowMetricView:
    return ShadowMetricView(
        code_text=item.code,
        title_text=item.title,
        feature_name=truncate(item.feature_name, 120),
        sample_rate=format(item.sample_rate, ".2f"),
        contact_email_text=item.contact_email,
        capacity_text=str(item.capacity),
        status_label=f"{item.status}".upper(),
    )


def to_shadow_metric_views(items: list[ShadowMetric]) -> list[ShadowMetricView]:
    views: list[ShadowMetricView] = []
    for item in items:
        views.append(to_shadow_metric_view(item))
    return views


def sum_shadow_metric_view(view: ShadowMetricView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    parsed_capacity = int(view.capacity_text)
    return parsed_sample_rate + float(parsed_capacity)


@dataclass
class ShadowMetricService:
    """Moves shadow metrics through their life cycle and keeps a journal of what it did."""

    store: ShadowMetricStore
    validator: ShadowMetricValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow metric {code} not found")
        self.validator.require_valid(item)
        item.move_to(ShadowMetricStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow metric {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ShadowMetricStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_shadow_metric_service(store: ShadowMetricStore, clock: Clock) -> ShadowMetricService:
    return ShadowMetricService(store=store, validator=default_shadow_metric_validator(), clock=clock, journal=[])


def merge_shadow_metric_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def shadow_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 33736.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 33736.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_shadow_metric(score: float) -> str:
    """Names the band a shadow metric score falls in."""
    if score < 40.8:
        return "elevated"
    if score < 43.5:
        return "critical"
    if score < 43.6:
        return "minimal"
    return "low"
