"""Default audit metrics: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class DefaultAuditMetricStatus(StrEnum):
    """Where a default audit metric is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class DefaultAuditMetric:
    """A default audit metric. Its code is unique within a tenant."""

    code: str
    title: str
    ratio: float
    dataset_id: str
    discount: float
    status: DefaultAuditMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultAuditMetricStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultAuditMetricStatus) -> bool:
        match self.status:
            case DefaultAuditMetricStatus.CREATED:
                return next_ == DefaultAuditMetricStatus.RETIRED
            case DefaultAuditMetricStatus.VALIDATED:
                match next_:
                    case DefaultAuditMetricStatus.PUBLISHED | DefaultAuditMetricStatus.RETIRED:
                        return True
                return False
            case DefaultAuditMetricStatus.PUBLISHED:
                return next_ == DefaultAuditMetricStatus.RETIRED
        return False

    def move_to(self, next_: DefaultAuditMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default audit metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def net_exposure(self) -> float:
        return round(self.discount + self.ratio, 2)

    def copy(self) -> DefaultAuditMetric:
        return DefaultAuditMetric(
            code=self.code,
            title=self.title,
            ratio=self.ratio,
            dataset_id=self.dataset_id,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_default_audit_metric(code: str, title: str) -> DefaultAuditMetric:
    """Starts a default audit metric in status created."""
    return DefaultAuditMetric(
        code=code,
        title=title,
        ratio=0.0,
        dataset_id="",
        discount=0.0,
        status=DefaultAuditMetricStatus.CREATED,
    )


class DefaultAuditMetricRule(Protocol):
    """A rule a default audit metric must pass. Check returns its problems, or none."""

    def check(self, item: DefaultAuditMetric) -> list[str]: ...


@dataclass
class DefaultAuditMetricRequiredTitleRule:
    message: str

    def check(self, item: DefaultAuditMetric) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultAuditMetricDiscountRangeRule:
    min: float
    max: float

    def check(self, item: DefaultAuditMetric) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class DefaultAuditMetricRequiredCodeRule:
    message: str

    def check(self, item: DefaultAuditMetric) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultAuditMetricAllowedCodeRule:
    allowed: list[str]

    def check(self, item: DefaultAuditMetric) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is missing"]
        return []


@dataclass
class DefaultAuditMetricCodePrefixRule:
    prefix: str

    def check(self, item: DefaultAuditMetric) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultAuditMetricDatasetIdLengthRule:
    max_length: int

    def check(self, item: DefaultAuditMetric) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultAuditMetricValidator:
    """Runs every rule of a default audit metric."""

    rules: list[DefaultAuditMetricRule]

    def validate(self, item: DefaultAuditMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultAuditMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultAuditMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_audit_metric_validator() -> DefaultAuditMetricValidator:
    return DefaultAuditMetricValidator(
        rules=[DefaultAuditMetricRequiredTitleRule(message="default audit metric needs an entry"), DefaultAuditMetricDiscountRangeRule(min=2.1, max=527.4), DefaultAuditMetricRequiredCodeRule(message="default audit metric needs an entry"), DefaultAuditMetricAllowedCodeRule(allowed=[]), DefaultAuditMetricCodePrefixRule(prefix="OPS"), DefaultAuditMetricDatasetIdLengthRule(max_length=86400)],
    )


class DefaultAuditMetricStore(Protocol):
    """Keeps default audit metrics by code."""

    def find(self, code: str) -> DefaultAuditMetric | None: ...

    def save(self, item: DefaultAuditMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultAuditMetric]: ...


@dataclass
class MemoryDefaultAuditMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultAuditMetric]
    order: list[str]

    def find(self, code: str) -> DefaultAuditMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultAuditMetric) -> None:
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

    def list(self) -> list[DefaultAuditMetric]:
        out: list[DefaultAuditMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_audit_metric_store() -> DefaultAuditMetricStore:
    return MemoryDefaultAuditMetricStore(items={}, order=[])


@dataclass
class CachedDefaultAuditMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultAuditMetricStore
    entries: dict[str, DefaultAuditMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultAuditMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultAuditMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultAuditMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultAuditMetric]:
        return self.inner.list()


def new_cached_default_audit_metric_store(
    inner: MemoryDefaultAuditMetricStore,
    ttl: int,
    clock: Clock,
) -> DefaultAuditMetricStore:
    return CachedDefaultAuditMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultAuditMetricQuery:
    """Selects default audit metrics. Empty fields match all."""

    title: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultAuditMetric) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultAuditMetric]) -> list[DefaultAuditMetric]:
        matched: list[DefaultAuditMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_audit_metrics(
    store: DefaultAuditMetricStore,
    query: DefaultAuditMetricQuery,
) -> list[DefaultAuditMetric]:
    return query.apply(store.list())


@dataclass
class DefaultAuditMetricView:
    """How screens and exports show a default audit metric."""

    code: str
    title: str
    ratio: str
    dataset_id: str
    discount: str
    status_label: str


def to_default_audit_metric_view(item: DefaultAuditMetric) -> DefaultAuditMetricView:
    return DefaultAuditMetricView(
        code=truncate(item.code, 64),
        title=item.title,
        ratio=format(item.ratio, ".2f"),
        dataset_id=item.dataset_id,
        discount=format(item.discount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_default_audit_metric_views(items: list[DefaultAuditMetric]) -> list[DefaultAuditMetricView]:
    views: list[DefaultAuditMetricView] = []
    for item in items:
        views.append(to_default_audit_metric_view(item))
    return views


def sum_default_audit_metric_view(view: DefaultAuditMetricView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_discount = float(view.discount)
    return parsed_ratio + parsed_discount


@dataclass
class DefaultAuditMetricWorkflow:
    """Moves default audit metrics through their life cycle and keeps a journal of what it did."""

    store: DefaultAuditMetricStore
    validator: DefaultAuditMetricValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default audit metric {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultAuditMetricStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default audit metric {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultAuditMetricStatus.RETIRED)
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


def new_default_audit_metric_workflow(store: DefaultAuditMetricStore, clock: Clock) -> DefaultAuditMetricWorkflow:
    return DefaultAuditMetricWorkflow(
        store=store,
        validator=default_default_audit_metric_validator(),
        clock=clock,
        journal=[],
    )


def default_audit_metric_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.31
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def default_audit_metric_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def merge_default_audit_metric_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_default_audit_metric_code(code: str) -> str:
    """Puts a default audit metric code in its canonical DAM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DAM-"):
        return clean
    return f"DAM-{clean.replace(' ', '-')}"
