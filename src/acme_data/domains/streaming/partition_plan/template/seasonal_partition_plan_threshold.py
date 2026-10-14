"""Seasonal partition plan thresholds: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize, truncate


class SeasonalPartitionPlanThresholdStatus(StrEnum):
    """Where a seasonal partition plan threshold is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class SeasonalPartitionPlanThreshold:
    """A seasonal partition plan threshold as the partition plan team keeps it."""

    code: str
    name: str
    ratio: float
    currency: str
    quantity: int
    row_count: int
    locale: str
    ceiling: float
    status: SeasonalPartitionPlanThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalPartitionPlanThresholdStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: SeasonalPartitionPlanThresholdStatus) -> bool:
        match self.status:
            case SeasonalPartitionPlanThresholdStatus.IDLE:
                return next_ == SeasonalPartitionPlanThresholdStatus.READY
            case SeasonalPartitionPlanThresholdStatus.WARMING:
                return next_ == SeasonalPartitionPlanThresholdStatus.DRAINING or next_ == SeasonalPartitionPlanThresholdStatus.STOPPED
            case SeasonalPartitionPlanThresholdStatus.READY:
                match next_:
                    case SeasonalPartitionPlanThresholdStatus.STOPPED:
                        return True
                return False
            case SeasonalPartitionPlanThresholdStatus.DRAINING:
                match next_:
                    case SeasonalPartitionPlanThresholdStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalPartitionPlanThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal partition plan threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'seasonal partition plan threshold'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(float(self.row_count) + float(self.quantity), 2)

    def copy(self) -> SeasonalPartitionPlanThreshold:
        return SeasonalPartitionPlanThreshold(
            code=self.code,
            name=self.name,
            ratio=self.ratio,
            currency=self.currency,
            quantity=self.quantity,
            row_count=self.row_count,
            locale=self.locale,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_seasonal_partition_plan_threshold(code: str, name: str) -> SeasonalPartitionPlanThreshold:
    """Starts a seasonal partition plan threshold in status idle."""
    return SeasonalPartitionPlanThreshold(
        code=code,
        name=name,
        ratio=0.0,
        currency="",
        quantity=0,
        row_count=0,
        locale="",
        ceiling=0.0,
        status=SeasonalPartitionPlanThresholdStatus.IDLE,
    )


class SeasonalPartitionPlanThresholdRule(Protocol):
    """A rule a seasonal partition plan threshold must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalPartitionPlanThreshold) -> list[str]: ...


@dataclass
class SeasonalPartitionPlanThresholdRatioRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalPartitionPlanThreshold) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class SeasonalPartitionPlanThresholdLocaleLengthRule:
    max_length: int

    def check(self, item: SeasonalPartitionPlanThreshold) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalPartitionPlanThresholdCurrencyLengthRule:
    max_length: int

    def check(self, item: SeasonalPartitionPlanThreshold) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalPartitionPlanThresholdRequiredCodeRule:
    message: str

    def check(self, item: SeasonalPartitionPlanThreshold) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalPartitionPlanThresholdValidator:
    """Runs every rule of a seasonal partition plan threshold."""

    rules: list[SeasonalPartitionPlanThresholdRule]

    def validate(self, item: SeasonalPartitionPlanThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalPartitionPlanThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalPartitionPlanThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_partition_plan_threshold_validator() -> SeasonalPartitionPlanThresholdValidator:
    return SeasonalPartitionPlanThresholdValidator(
        rules=[SeasonalPartitionPlanThresholdRatioRangeRule(min=7.2, max=4111.4), SeasonalPartitionPlanThresholdLocaleLengthRule(max_length=64), SeasonalPartitionPlanThresholdCurrencyLengthRule(max_length=80), SeasonalPartitionPlanThresholdRequiredCodeRule(message="seasonal partition plan threshold needs an entry")],
    )


class SeasonalPartitionPlanThresholdStore(Protocol):
    """Keeps seasonal partition plan thresholds by code."""

    def find(self, code: str) -> SeasonalPartitionPlanThreshold | None: ...

    def save(self, item: SeasonalPartitionPlanThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalPartitionPlanThreshold]: ...


@dataclass
class MemorySeasonalPartitionPlanThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalPartitionPlanThreshold]
    order: list[str]

    def find(self, code: str) -> SeasonalPartitionPlanThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalPartitionPlanThreshold) -> None:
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

    def list(self) -> list[SeasonalPartitionPlanThreshold]:
        out: list[SeasonalPartitionPlanThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_partition_plan_threshold_store() -> SeasonalPartitionPlanThresholdStore:
    return MemorySeasonalPartitionPlanThresholdStore(items={}, order=[])


@dataclass
class CachedSeasonalPartitionPlanThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalPartitionPlanThresholdStore
    entries: dict[str, SeasonalPartitionPlanThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalPartitionPlanThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalPartitionPlanThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalPartitionPlanThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalPartitionPlanThreshold]:
        return self.inner.list()


def new_cached_seasonal_partition_plan_threshold_store(
    inner: MemorySeasonalPartitionPlanThresholdStore,
    ttl: int,
    clock: Clock,
) -> SeasonalPartitionPlanThresholdStore:
    return CachedSeasonalPartitionPlanThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalPartitionPlanThresholdQuery:
    """Selects seasonal partition plan thresholds. Empty fields match all."""

    locale: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalPartitionPlanThreshold) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalPartitionPlanThreshold]) -> list[SeasonalPartitionPlanThreshold]:
        matched: list[SeasonalPartitionPlanThreshold] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_partition_plan_thresholds(
    store: SeasonalPartitionPlanThresholdStore,
    query: SeasonalPartitionPlanThresholdQuery,
) -> list[SeasonalPartitionPlanThreshold]:
    return query.apply(store.list())


@dataclass
class SeasonalPartitionPlanThresholdView:
    """How screens and exports show a seasonal partition plan threshold."""

    code_text: str
    name_text: str
    ratio: str
    currency: str
    quantity: str
    row_count_text: str
    locale: str
    ceiling: str
    status_label: str


def to_seasonal_partition_plan_threshold_view(
    item: SeasonalPartitionPlanThreshold,
) -> SeasonalPartitionPlanThresholdView:
    return SeasonalPartitionPlanThresholdView(
        code_text=item.code,
        name_text=truncate(item.name, 40),
        ratio=format(item.ratio, ".2f"),
        currency=item.currency,
        quantity=str(item.quantity),
        row_count_text=str(item.row_count),
        locale=item.locale,
        ceiling=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_partition_plan_threshold_views(
    items: list[SeasonalPartitionPlanThreshold],
) -> list[SeasonalPartitionPlanThresholdView]:
    views: list[SeasonalPartitionPlanThresholdView] = []
    for item in items:
        views.append(to_seasonal_partition_plan_threshold_view(item))
    return views


def sum_seasonal_partition_plan_threshold_view(view: SeasonalPartitionPlanThresholdView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_quantity = int(view.quantity)
    parsed_row_count = int(view.row_count_text)
    return parsed_ratio + float(parsed_quantity) + float(parsed_row_count)


@dataclass
class SeasonalPartitionPlanThresholdCoordinator:
    """Moves seasonal partition plan thresholds through their life cycle and keeps a journal of what it did."""

    store: SeasonalPartitionPlanThresholdStore
    validator: SeasonalPartitionPlanThresholdValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal partition plan threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalPartitionPlanThresholdStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal partition plan threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalPartitionPlanThresholdStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_seasonal_partition_plan_threshold_coordinator(
    store: SeasonalPartitionPlanThresholdStore,
    clock: Clock,
) -> SeasonalPartitionPlanThresholdCoordinator:
    return SeasonalPartitionPlanThresholdCoordinator(
        store=store,
        validator=default_seasonal_partition_plan_threshold_validator(),
        clock=clock,
        journal=[],
    )


def seasonal_partition_plan_threshold_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 79591.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 79591.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_seasonal_partition_plan_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
