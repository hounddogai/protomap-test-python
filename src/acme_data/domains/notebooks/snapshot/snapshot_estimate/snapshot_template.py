"""Snapshot templates: the record, its validation rules, stores, views, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.parameter.parameter_target.fallback_parameter_rule import (
    FallbackParameterRule,
    classify_fallback_parameter_rule,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class SnapshotTemplateStatus(StrEnum):
    """Where a snapshot template is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class SnapshotTemplate:
    """A snapshot template as the snapshot team keeps it."""

    code: str
    title: str
    updated_at: int
    rate: float
    description: str
    partition: str
    notes: str
    weight: float
    status: SnapshotTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SnapshotTemplateStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: SnapshotTemplateStatus) -> bool:
        match self.status:
            case SnapshotTemplateStatus.OPEN:
                match next_:
                    case SnapshotTemplateStatus.IN_REVIEW:
                        return True
                return False
            case SnapshotTemplateStatus.IN_REVIEW:
                match next_:
                    case SnapshotTemplateStatus.ARCHIVED:
                        return True
                return False
            case SnapshotTemplateStatus.RESOLVED:
                return next_ == SnapshotTemplateStatus.REOPENED or next_ == SnapshotTemplateStatus.ARCHIVED
            case SnapshotTemplateStatus.REOPENED:
                match next_:
                    case SnapshotTemplateStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: SnapshotTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"snapshot template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'snapshot template'} {self.code}"

    def weighted_total(self) -> float:
        return round(self.rate + float(self.updated_at), 2)

    def copy(self) -> SnapshotTemplate:
        return SnapshotTemplate(
            code=self.code,
            title=self.title,
            updated_at=self.updated_at,
            rate=self.rate,
            description=self.description,
            partition=self.partition,
            notes=self.notes,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_snapshot_template(code: str, title: str) -> SnapshotTemplate:
    """Starts a snapshot template in status open."""
    return SnapshotTemplate(
        code=code,
        title=title,
        updated_at=0,
        rate=0.0,
        description="",
        partition="",
        notes="",
        weight=0.0,
        status=SnapshotTemplateStatus.OPEN,
    )


class SnapshotTemplateRule(Protocol):
    """A rule a snapshot template must pass. Check returns its problems, or none."""

    def check(self, item: SnapshotTemplate) -> list[str]: ...


@dataclass
class SnapshotTemplateRateRangeRule:
    min: float
    max: float

    def check(self, item: SnapshotTemplate) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SnapshotTemplateAllowedCodeRule:
    allowed: list[str]

    def check(self, item: SnapshotTemplate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is not allowed"]
        return []


@dataclass
class SnapshotTemplateUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: SnapshotTemplate) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SnapshotTemplateCodeLengthRule:
    max_length: int

    def check(self, item: SnapshotTemplate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SnapshotTemplateDescriptionLengthRule:
    max_length: int

    def check(self, item: SnapshotTemplate) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SnapshotTemplateWeightRangeRule:
    min: float
    max: float

    def check(self, item: SnapshotTemplate) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class SnapshotTemplateValidator:
    """Runs every rule of a snapshot template."""

    rules: list[SnapshotTemplateRule]

    def validate(self, item: SnapshotTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SnapshotTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SnapshotTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_snapshot_template_validator() -> SnapshotTemplateValidator:
    return SnapshotTemplateValidator(
        rules=[SnapshotTemplateRateRangeRule(min=8.3, max=3090.8), SnapshotTemplateAllowedCodeRule(allowed=[]), SnapshotTemplateUpdatedAtRangeRule(min=16, max=1000), SnapshotTemplateCodeLengthRule(max_length=120), SnapshotTemplateDescriptionLengthRule(max_length=32), SnapshotTemplateWeightRangeRule(min=5.1, max=1429.5)],
    )


class SnapshotTemplateStore(Protocol):
    """Keeps snapshot templates by code."""

    def find(self, code: str) -> SnapshotTemplate | None: ...

    def save(self, item: SnapshotTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SnapshotTemplate]: ...


@dataclass
class MemorySnapshotTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SnapshotTemplate]
    order: list[str]

    def find(self, code: str) -> SnapshotTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SnapshotTemplate) -> None:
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

    def list(self) -> list[SnapshotTemplate]:
        out: list[SnapshotTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_snapshot_template_store() -> SnapshotTemplateStore:
    return MemorySnapshotTemplateStore(items={}, order=[])


@dataclass
class CachedSnapshotTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySnapshotTemplateStore
    entries: dict[str, SnapshotTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SnapshotTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SnapshotTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SnapshotTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SnapshotTemplate]:
        return self.inner.list()


def new_cached_snapshot_template_store(
    inner: MemorySnapshotTemplateStore,
    ttl: int,
    clock: Clock,
) -> SnapshotTemplateStore:
    return CachedSnapshotTemplateStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SnapshotTemplateQuery:
    """Selects snapshot templates. Empty fields match all."""

    title: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: SnapshotTemplate) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SnapshotTemplate]) -> list[SnapshotTemplate]:
        matched: list[SnapshotTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_snapshot_templates(store: SnapshotTemplateStore, query: SnapshotTemplateQuery) -> list[SnapshotTemplate]:
    return query.apply(store.list())


@dataclass
class SnapshotTemplateView:
    """How screens and exports show a snapshot template."""

    code_text: str
    title_text: str
    updated_at: str
    rate: str
    description: str
    partition: str
    notes_text: str
    weight_text: str
    status_label: str


def to_snapshot_template_view(item: SnapshotTemplate) -> SnapshotTemplateView:
    return SnapshotTemplateView(
        code_text=item.code,
        title_text=item.title,
        updated_at=str(item.updated_at),
        rate=format(item.rate, ".2f"),
        description=item.description,
        partition=item.partition,
        notes_text=truncate(item.notes, 40),
        weight_text=format(item.weight, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_snapshot_template_views(items: list[SnapshotTemplate]) -> list[SnapshotTemplateView]:
    views: list[SnapshotTemplateView] = []
    for item in items:
        views.append(to_snapshot_template_view(item))
    return views


def sum_snapshot_template_view(view: SnapshotTemplateView) -> float:
    parsed_updated_at = int(view.updated_at)
    parsed_rate = float(view.rate)
    parsed_weight = float(view.weight_text)
    return float(parsed_updated_at) + parsed_rate + parsed_weight


@dataclass
class SnapshotTemplateService:
    """Moves snapshot templates through their life cycle and keeps a journal of what it did."""

    store: SnapshotTemplateStore
    validator: SnapshotTemplateValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"snapshot template {code} not found")
        self.validator.require_valid(item)
        item.move_to(SnapshotTemplateStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"snapshot template {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SnapshotTemplateStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_snapshot_template_service(store: SnapshotTemplateStore, clock: Clock) -> SnapshotTemplateService:
    return SnapshotTemplateService(
        store=store,
        validator=default_snapshot_template_validator(),
        clock=clock,
        journal=[],
    )


def normalize_snapshot_template_code(code: str) -> str:
    """Puts a snapshot template code in its canonical ST- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ST-"):
        return clean
    return f"ST-{clean.replace(' ', '-')}"


def merge_snapshot_template_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def snapshot_template_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.86
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def snapshot_template_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 39301.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 39301.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_fallback_parameter_rules_for_template(items: list[FallbackParameterRule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_snapshot_templates_from_rule(items: list[FallbackParameterRule]) -> list[SnapshotTemplate]:
    out: list[SnapshotTemplate] = []
    for item in items:
        derived = new_snapshot_template(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def match_snapshot_template(item: SnapshotTemplate) -> str:
    return classify_fallback_parameter_rule(item.weighted_total())
