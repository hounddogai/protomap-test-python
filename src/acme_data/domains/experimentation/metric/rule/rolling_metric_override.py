"""Rolling metric overrides: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class RollingMetricOverrideStatus(StrEnum):
    """Where a rolling metric override is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RollingMetricOverride:
    """A rolling metric override as the metric team keeps it."""

    code: str
    title: str
    partition: str
    sample_rate: float
    category: str
    locale: str
    priority: int
    summary: str
    status: RollingMetricOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingMetricOverrideStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RollingMetricOverrideStatus) -> bool:
        match self.status:
            case RollingMetricOverrideStatus.OPEN:
                return next_ == RollingMetricOverrideStatus.IN_REVIEW or next_ == RollingMetricOverrideStatus.ARCHIVED
            case RollingMetricOverrideStatus.IN_REVIEW:
                return next_ == RollingMetricOverrideStatus.RESOLVED
            case RollingMetricOverrideStatus.RESOLVED:
                match next_:
                    case RollingMetricOverrideStatus.ARCHIVED:
                        return True
                return False
            case RollingMetricOverrideStatus.REOPENED:
                match next_:
                    case RollingMetricOverrideStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingMetricOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling metric override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'rolling metric override'} {self.code}"

    def net_total(self) -> float:
        return round(float(self.priority) - self.sample_rate, 2)

    def copy(self) -> RollingMetricOverride:
        return RollingMetricOverride(
            code=self.code,
            title=self.title,
            partition=self.partition,
            sample_rate=self.sample_rate,
            category=self.category,
            locale=self.locale,
            priority=self.priority,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_rolling_metric_override(code: str, title: str) -> RollingMetricOverride:
    """Starts a rolling metric override in status open."""
    return RollingMetricOverride(
        code=code,
        title=title,
        partition="",
        sample_rate=0.0,
        category="",
        locale="",
        priority=0,
        summary="",
        status=RollingMetricOverrideStatus.OPEN,
    )


class RollingMetricOverrideRule(Protocol):
    """A rule a rolling metric override must pass. Check returns its problems, or none."""

    def check(self, item: RollingMetricOverride) -> list[str]: ...


@dataclass
class RollingMetricOverrideRequiredTitleRule:
    message: str

    def check(self, item: RollingMetricOverride) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingMetricOverrideRequiredCodeRule:
    message: str

    def check(self, item: RollingMetricOverride) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingMetricOverrideRequiredCategoryRule:
    message: str

    def check(self, item: RollingMetricOverride) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingMetricOverrideSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: RollingMetricOverride) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class RollingMetricOverrideCodePrefixRule:
    prefix: str

    def check(self, item: RollingMetricOverride) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingMetricOverrideValidator:
    """Runs every rule of a rolling metric override."""

    rules: list[RollingMetricOverrideRule]

    def validate(self, item: RollingMetricOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingMetricOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingMetricOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_metric_override_validator() -> RollingMetricOverrideValidator:
    return RollingMetricOverrideValidator(
        rules=[RollingMetricOverrideRequiredTitleRule(message="rolling metric override needs a value"), RollingMetricOverrideRequiredCodeRule(message="rolling metric override needs this field"), RollingMetricOverrideRequiredCategoryRule(message="rolling metric override needs this field"), RollingMetricOverrideSampleRateRangeRule(min=2.8, max=4498.4), RollingMetricOverrideCodePrefixRule(prefix="REF")],
    )


class RollingMetricOverrideStore(Protocol):
    """Keeps rolling metric overrides by code."""

    def find(self, code: str) -> RollingMetricOverride | None: ...

    def save(self, item: RollingMetricOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingMetricOverride]: ...


@dataclass
class MemoryRollingMetricOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingMetricOverride]
    order: list[str]

    def find(self, code: str) -> RollingMetricOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingMetricOverride) -> None:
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

    def list(self) -> list[RollingMetricOverride]:
        out: list[RollingMetricOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_metric_override_store() -> RollingMetricOverrideStore:
    return MemoryRollingMetricOverrideStore(items={}, order=[])


@dataclass
class CachedRollingMetricOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingMetricOverrideStore
    entries: dict[str, RollingMetricOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingMetricOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingMetricOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingMetricOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingMetricOverride]:
        return self.inner.list()


def new_cached_rolling_metric_override_store(
    inner: MemoryRollingMetricOverrideStore,
    ttl: int,
    clock: Clock,
) -> RollingMetricOverrideStore:
    return CachedRollingMetricOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingMetricOverrideQuery:
    """Selects rolling metric overrides. Empty fields match all."""

    category: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingMetricOverride) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingMetricOverride]) -> list[RollingMetricOverride]:
        matched: list[RollingMetricOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_metric_overrides(
    store: RollingMetricOverrideStore,
    query: RollingMetricOverrideQuery,
) -> list[RollingMetricOverride]:
    return query.apply(store.list())


@dataclass
class RollingMetricOverrideView:
    """How screens and exports show a rolling metric override."""

    code: str
    title_text: str
    partition: str
    sample_rate: str
    category_text: str
    locale: str
    priority: str
    summary: str
    status_label: str


def to_rolling_metric_override_view(item: RollingMetricOverride) -> RollingMetricOverrideView:
    return RollingMetricOverrideView(
        code=item.code,
        title_text=item.title,
        partition=truncate(item.partition, 64),
        sample_rate=format(item.sample_rate, ".2f"),
        category_text=truncate(item.category, 40),
        locale=item.locale,
        priority=str(item.priority),
        summary=truncate(item.summary, 120),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_metric_override_views(items: list[RollingMetricOverride]) -> list[RollingMetricOverrideView]:
    views: list[RollingMetricOverrideView] = []
    for item in items:
        views.append(to_rolling_metric_override_view(item))
    return views


def sum_rolling_metric_override_view(view: RollingMetricOverrideView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    parsed_priority = int(view.priority)
    return parsed_sample_rate + float(parsed_priority)


@dataclass
class RollingMetricOverrideManager:
    """Moves rolling metric overrides through their life cycle and keeps a journal of what it did."""

    store: RollingMetricOverrideStore
    validator: RollingMetricOverrideValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling metric override {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingMetricOverrideStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling metric override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingMetricOverrideStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_rolling_metric_override_manager(
    store: RollingMetricOverrideStore,
    clock: Clock,
) -> RollingMetricOverrideManager:
    return RollingMetricOverrideManager(
        store=store,
        validator=default_rolling_metric_override_validator(),
        clock=clock,
        journal=[],
    )


def rolling_metric_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 5281.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 5281.0:
            break
        spent += amount
        accepted += 1
    return accepted


def rolling_metric_override_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.7
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def rolling_metric_override_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600
