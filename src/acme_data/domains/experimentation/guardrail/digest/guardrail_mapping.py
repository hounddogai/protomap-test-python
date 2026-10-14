"""Guardrail mappings: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.experiment.mapping.adaptive_experiment_mapping import (
    AdaptiveExperimentMapping,
)
from acme_data.domains.experimentation.experiment.mapping.adaptive_experiment_metric import (
    normalize_adaptive_experiment_metric_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GuardrailMappingStatus(StrEnum):
    """Where a guardrail mapping is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class GuardrailMapping:
    """One guardrail mapping, with what the planners need to act on it."""

    code: str
    title: str
    locale: str
    capacity: int
    null_ratio: float
    status: GuardrailMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GuardrailMappingStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: GuardrailMappingStatus) -> bool:
        match self.status:
            case GuardrailMappingStatus.IDLE:
                match next_:
                    case GuardrailMappingStatus.WARMING | GuardrailMappingStatus.DRAINING:
                        return True
                return False
            case GuardrailMappingStatus.WARMING:
                match next_:
                    case GuardrailMappingStatus.READY | GuardrailMappingStatus.STOPPED:
                        return True
                return False
            case GuardrailMappingStatus.READY:
                match next_:
                    case GuardrailMappingStatus.DRAINING:
                        return True
                return False
            case GuardrailMappingStatus.DRAINING:
                match next_:
                    case GuardrailMappingStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: GuardrailMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"guardrail mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_volume(self) -> float:
        return round(float(self.capacity) * self.null_ratio, 2)

    def copy(self) -> GuardrailMapping:
        return GuardrailMapping(
            code=self.code,
            title=self.title,
            locale=self.locale,
            capacity=self.capacity,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_guardrail_mapping(code: str, title: str) -> GuardrailMapping:
    """Starts a guardrail mapping in status idle."""
    return GuardrailMapping(
        code=code,
        title=title,
        locale="",
        capacity=0,
        null_ratio=0.0,
        status=GuardrailMappingStatus.IDLE,
    )


class GuardrailMappingRule(Protocol):
    """A rule a guardrail mapping must pass. Check returns its problems, or none."""

    def check(self, item: GuardrailMapping) -> list[str]: ...


@dataclass
class GuardrailMappingCapacityRangeRule:
    min: int
    max: int

    def check(self, item: GuardrailMapping) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GuardrailMappingTitleLengthRule:
    max_length: int

    def check(self, item: GuardrailMapping) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GuardrailMappingRequiredTitleRule:
    message: str

    def check(self, item: GuardrailMapping) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class GuardrailMappingValidator:
    """Runs every rule of a guardrail mapping."""

    rules: list[GuardrailMappingRule]

    def validate(self, item: GuardrailMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GuardrailMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GuardrailMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_guardrail_mapping_validator() -> GuardrailMappingValidator:
    return GuardrailMappingValidator(
        rules=[GuardrailMappingCapacityRangeRule(min=64, max=86400), GuardrailMappingTitleLengthRule(max_length=1000), GuardrailMappingRequiredTitleRule(message="guardrail mapping needs an entry")],
    )


class GuardrailMappingStore(Protocol):
    """Keeps guardrail mappings by code."""

    def find(self, code: str) -> GuardrailMapping | None: ...

    def save(self, item: GuardrailMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GuardrailMapping]: ...


@dataclass
class MemoryGuardrailMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GuardrailMapping]
    order: list[str]

    def find(self, code: str) -> GuardrailMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GuardrailMapping) -> None:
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

    def list(self) -> list[GuardrailMapping]:
        out: list[GuardrailMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_guardrail_mapping_store() -> GuardrailMappingStore:
    return MemoryGuardrailMappingStore(items={}, order=[])


@dataclass
class CachedGuardrailMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGuardrailMappingStore
    entries: dict[str, GuardrailMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GuardrailMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GuardrailMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GuardrailMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GuardrailMapping]:
        return self.inner.list()


def new_cached_guardrail_mapping_store(
    inner: MemoryGuardrailMappingStore,
    ttl: int,
    clock: Clock,
) -> GuardrailMappingStore:
    return CachedGuardrailMappingStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class GuardrailMappingQuery:
    """Selects guardrail mappings. Empty fields match all."""

    locale: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: GuardrailMapping) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GuardrailMapping]) -> list[GuardrailMapping]:
        matched: list[GuardrailMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_guardrail_mappings(store: GuardrailMappingStore, query: GuardrailMappingQuery) -> list[GuardrailMapping]:
    return query.apply(store.list())


@dataclass
class GuardrailMappingView:
    """How screens and exports show a guardrail mapping."""

    code_text: str
    title: str
    locale: str
    capacity_text: str
    null_ratio: str
    status_label: str


def to_guardrail_mapping_view(item: GuardrailMapping) -> GuardrailMappingView:
    return GuardrailMappingView(
        code_text=truncate(item.code, 80),
        title=item.title,
        locale=item.locale,
        capacity_text=str(item.capacity),
        null_ratio=format(item.null_ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_guardrail_mapping_views(items: list[GuardrailMapping]) -> list[GuardrailMappingView]:
    views: list[GuardrailMappingView] = []
    for item in items:
        views.append(to_guardrail_mapping_view(item))
    return views


def sum_guardrail_mapping_view(view: GuardrailMappingView) -> float:
    parsed_capacity = int(view.capacity_text)
    parsed_null_ratio = float(view.null_ratio)
    return float(parsed_capacity) + parsed_null_ratio


@dataclass
class GuardrailMappingReport:
    """Totals of guardrail mappings by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_guardrail_mapping_report(
    title: str,
    items: list[GuardrailMapping],
    clock: Clock,
) -> GuardrailMappingReport:
    groups: dict[str, list[GuardrailMapping]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GuardrailMapping] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return GuardrailMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GuardrailMappingService:
    """Moves guardrail mappings through their life cycle and keeps a journal of what it did."""

    store: GuardrailMappingStore
    validator: GuardrailMappingValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(GuardrailMappingStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GuardrailMappingStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_guardrail_mapping_service(store: GuardrailMappingStore, clock: Clock) -> GuardrailMappingService:
    return GuardrailMappingService(
        store=store,
        validator=default_guardrail_mapping_validator(),
        clock=clock,
        journal=[],
    )


def merge_guardrail_mapping_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def guardrail_mapping_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.51
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def guardrail_mapping_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 98190.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 98190.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_guardrail_mapping() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("guardrail-mapping")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_adaptive_experiment_mappings_for_mapping(items: list[AdaptiveExperimentMapping]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_guardrail_mappings_from_mapping(items: list[AdaptiveExperimentMapping]) -> list[GuardrailMapping]:
    out: list[GuardrailMapping] = []
    for item in items:
        derived = new_guardrail_mapping(item.code + "-next", item.label())
        out.append(derived)
    return out


def rank_guardrail_mapping(item: GuardrailMapping) -> str:
    return normalize_adaptive_experiment_metric_code(item.code)
