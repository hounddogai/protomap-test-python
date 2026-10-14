"""Adaptive parameter thresholds: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class AdaptiveParameterThresholdStatus(StrEnum):
    """Where a adaptive parameter threshold is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class AdaptiveParameterThreshold:
    """A adaptive parameter threshold as the parameter team keeps it."""

    code: str
    label: str
    segment: str
    window_days: int
    floor_value: float
    retries: int
    model_id: str
    approved: bool
    status: AdaptiveParameterThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveParameterThresholdStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveParameterThresholdStatus) -> bool:
        match self.status:
            case AdaptiveParameterThresholdStatus.CREATED:
                match next_:
                    case AdaptiveParameterThresholdStatus.PUBLISHED:
                        return True
                return False
            case AdaptiveParameterThresholdStatus.VALIDATED:
                return next_ == AdaptiveParameterThresholdStatus.RETIRED
            case AdaptiveParameterThresholdStatus.PUBLISHED:
                match next_:
                    case AdaptiveParameterThresholdStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveParameterThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive parameter threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def net_total(self) -> float:
        return round(float(self.window_days) - float(self.retries), 2)

    def copy(self) -> AdaptiveParameterThreshold:
        return AdaptiveParameterThreshold(
            code=self.code,
            label=self.label,
            segment=self.segment,
            window_days=self.window_days,
            floor_value=self.floor_value,
            retries=self.retries,
            model_id=self.model_id,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_adaptive_parameter_threshold(code: str, label: str) -> AdaptiveParameterThreshold:
    """Starts a adaptive parameter threshold in status created."""
    return AdaptiveParameterThreshold(
        code=code,
        label=label,
        segment="",
        window_days=0,
        floor_value=0.0,
        retries=0,
        model_id="",
        approved=False,
        status=AdaptiveParameterThresholdStatus.CREATED,
    )


class AdaptiveParameterThresholdRule(Protocol):
    """A rule a adaptive parameter threshold must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveParameterThreshold) -> list[str]: ...


@dataclass
class AdaptiveParameterThresholdSegmentLengthRule:
    max_length: int

    def check(self, item: AdaptiveParameterThreshold) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveParameterThresholdLabelLengthRule:
    max_length: int

    def check(self, item: AdaptiveParameterThreshold) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveParameterThresholdAllowedLabelRule:
    allowed: list[str]

    def check(self, item: AdaptiveParameterThreshold) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is stale"]
        return []


@dataclass
class AdaptiveParameterThresholdValidator:
    """Runs every rule of a adaptive parameter threshold."""

    rules: list[AdaptiveParameterThresholdRule]

    def validate(self, item: AdaptiveParameterThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveParameterThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveParameterThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_parameter_threshold_validator() -> AdaptiveParameterThresholdValidator:
    return AdaptiveParameterThresholdValidator(
        rules=[AdaptiveParameterThresholdSegmentLengthRule(max_length=255), AdaptiveParameterThresholdLabelLengthRule(max_length=32), AdaptiveParameterThresholdAllowedLabelRule(allowed=["pending"])],
    )


class AdaptiveParameterThresholdStore(Protocol):
    """Keeps adaptive parameter thresholds by code."""

    def find(self, code: str) -> AdaptiveParameterThreshold | None: ...

    def save(self, item: AdaptiveParameterThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveParameterThreshold]: ...


@dataclass
class MemoryAdaptiveParameterThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveParameterThreshold]
    order: list[str]

    def find(self, code: str) -> AdaptiveParameterThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveParameterThreshold) -> None:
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

    def list(self) -> list[AdaptiveParameterThreshold]:
        out: list[AdaptiveParameterThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_parameter_threshold_store() -> AdaptiveParameterThresholdStore:
    return MemoryAdaptiveParameterThresholdStore(items={}, order=[])


@dataclass
class CachedAdaptiveParameterThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveParameterThresholdStore
    entries: dict[str, AdaptiveParameterThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveParameterThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveParameterThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveParameterThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveParameterThreshold]:
        return self.inner.list()


def new_cached_adaptive_parameter_threshold_store(
    inner: MemoryAdaptiveParameterThresholdStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveParameterThresholdStore:
    return CachedAdaptiveParameterThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveParameterThresholdQuery:
    """Selects adaptive parameter thresholds. Empty fields match all."""

    segment: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveParameterThreshold) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveParameterThreshold]) -> list[AdaptiveParameterThreshold]:
        matched: list[AdaptiveParameterThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_parameter_thresholds(
    store: AdaptiveParameterThresholdStore,
    query: AdaptiveParameterThresholdQuery,
) -> list[AdaptiveParameterThreshold]:
    return query.apply(store.list())


@dataclass
class AdaptiveParameterThresholdView:
    """How screens and exports show a adaptive parameter threshold."""

    code_text: str
    label: str
    segment: str
    window_days_text: str
    floor_value: str
    retries_text: str
    model_id_text: str
    approved: str
    status_label: str


def to_adaptive_parameter_threshold_view(item: AdaptiveParameterThreshold) -> AdaptiveParameterThresholdView:
    return AdaptiveParameterThresholdView(
        code_text=item.code,
        label=item.label,
        segment=item.segment,
        window_days_text=str(item.window_days),
        floor_value=format(item.floor_value, ".2f"),
        retries_text=str(item.retries),
        model_id_text=truncate(item.model_id, 120),
        approved=f"{item.approved}",
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_parameter_threshold_views(
    items: list[AdaptiveParameterThreshold],
) -> list[AdaptiveParameterThresholdView]:
    views: list[AdaptiveParameterThresholdView] = []
    for item in items:
        views.append(to_adaptive_parameter_threshold_view(item))
    return views


def sum_adaptive_parameter_threshold_view(view: AdaptiveParameterThresholdView) -> float:
    parsed_window_days = int(view.window_days_text)
    parsed_floor_value = float(view.floor_value)
    parsed_retries = int(view.retries_text)
    return float(parsed_window_days) + parsed_floor_value + float(parsed_retries)


@dataclass
class AdaptiveParameterThresholdService:
    """Moves adaptive parameter thresholds through their life cycle and keeps a journal of what it did."""

    store: AdaptiveParameterThresholdStore
    validator: AdaptiveParameterThresholdValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive parameter threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveParameterThresholdStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive parameter threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveParameterThresholdStatus.RETIRED)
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


def new_adaptive_parameter_threshold_service(
    store: AdaptiveParameterThresholdStore,
    clock: Clock,
) -> AdaptiveParameterThresholdService:
    return AdaptiveParameterThresholdService(
        store=store,
        validator=default_adaptive_parameter_threshold_validator(),
        clock=clock,
        journal=[],
    )


def merge_adaptive_parameter_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def adaptive_parameter_threshold_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 44892.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 44892.0:
            break
        spent += amount
        accepted += 1
    return accepted


def adaptive_parameter_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.76
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
