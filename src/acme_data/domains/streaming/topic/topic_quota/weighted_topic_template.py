"""Weighted topic templates: the record, its validation rules, stores, reports, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.partition_plan.plan_mapping.tiered_partition_plan_mapping import (
    TieredPartitionPlanMapping,
    classify_tiered_partition_plan_mapping,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedTopicTemplateStatus(StrEnum):
    """Where a weighted topic template is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class WeightedTopicTemplate:
    """The record of a weighted topic template and its current status."""

    code: str
    label: str
    updated_at: int
    source: str
    attributes: dict[str, str]
    title: str
    currency: str
    contact_email: str
    status: WeightedTopicTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedTopicTemplateStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: WeightedTopicTemplateStatus) -> bool:
        match self.status:
            case WeightedTopicTemplateStatus.DRAFT:
                match next_:
                    case WeightedTopicTemplateStatus.CLOSED:
                        return True
                return False
            case WeightedTopicTemplateStatus.PENDING:
                match next_:
                    case WeightedTopicTemplateStatus.CLOSED:
                        return True
                return False
            case WeightedTopicTemplateStatus.ACTIVE:
                match next_:
                    case WeightedTopicTemplateStatus.CLOSED:
                        return True
                return False
            case WeightedTopicTemplateStatus.SUSPENDED:
                match next_:
                    case WeightedTopicTemplateStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedTopicTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted topic template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{'weighted topic template'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.updated_at)

    def copy(self) -> WeightedTopicTemplate:
        return WeightedTopicTemplate(
            code=self.code,
            label=self.label,
            updated_at=self.updated_at,
            source=self.source,
            attributes=self.attributes,
            title=self.title,
            currency=self.currency,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_weighted_topic_template(code: str, label: str) -> WeightedTopicTemplate:
    """Starts a weighted topic template in status draft."""
    return WeightedTopicTemplate(
        code=code,
        label=label,
        updated_at=0,
        source="",
        attributes={},
        title="",
        currency="",
        contact_email="",
        status=WeightedTopicTemplateStatus.DRAFT,
    )


class WeightedTopicTemplateRule(Protocol):
    """A rule a weighted topic template must pass. Check returns its problems, or none."""

    def check(self, item: WeightedTopicTemplate) -> list[str]: ...


@dataclass
class WeightedTopicTemplateAllowedSourceRule:
    allowed: list[str]

    def check(self, item: WeightedTopicTemplate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.source) in self.allowed:
            return [f"source {item.source} is unknown"]
        return []


@dataclass
class WeightedTopicTemplateUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: WeightedTopicTemplate) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class WeightedTopicTemplateTitleLengthRule:
    max_length: int

    def check(self, item: WeightedTopicTemplate) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedTopicTemplateCodePrefixRule:
    prefix: str

    def check(self, item: WeightedTopicTemplate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedTopicTemplateCodeLengthRule:
    max_length: int

    def check(self, item: WeightedTopicTemplate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedTopicTemplateValidator:
    """Runs every rule of a weighted topic template."""

    rules: list[WeightedTopicTemplateRule]

    def validate(self, item: WeightedTopicTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedTopicTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedTopicTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_topic_template_validator() -> WeightedTopicTemplateValidator:
    return WeightedTopicTemplateValidator(
        rules=[WeightedTopicTemplateAllowedSourceRule(allowed=["fallback", "adaptive"]), WeightedTopicTemplateUpdatedAtRangeRule(min=16, max=3600), WeightedTopicTemplateTitleLengthRule(max_length=255), WeightedTopicTemplateCodePrefixRule(prefix="ACM"), WeightedTopicTemplateCodeLengthRule(max_length=80)],
    )


class WeightedTopicTemplateStore(Protocol):
    """Keeps weighted topic templates by code."""

    def find(self, code: str) -> WeightedTopicTemplate | None: ...

    def save(self, item: WeightedTopicTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedTopicTemplate]: ...


@dataclass
class MemoryWeightedTopicTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedTopicTemplate]
    order: list[str]

    def find(self, code: str) -> WeightedTopicTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedTopicTemplate) -> None:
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

    def list(self) -> list[WeightedTopicTemplate]:
        out: list[WeightedTopicTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_topic_template_store() -> WeightedTopicTemplateStore:
    return MemoryWeightedTopicTemplateStore(items={}, order=[])


@dataclass
class CachedWeightedTopicTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedTopicTemplateStore
    entries: dict[str, WeightedTopicTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedTopicTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedTopicTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedTopicTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedTopicTemplate]:
        return self.inner.list()


def new_cached_weighted_topic_template_store(
    inner: MemoryWeightedTopicTemplateStore,
    ttl: int,
    clock: Clock,
) -> WeightedTopicTemplateStore:
    return CachedWeightedTopicTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedTopicTemplateQuery:
    """Selects weighted topic templates. Empty fields match all."""

    source: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedTopicTemplate) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedTopicTemplate]) -> list[WeightedTopicTemplate]:
        matched: list[WeightedTopicTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_topic_templates(
    store: WeightedTopicTemplateStore,
    query: WeightedTopicTemplateQuery,
) -> list[WeightedTopicTemplate]:
    return query.apply(store.list())


@dataclass
class WeightedTopicTemplateReport:
    """Totals of weighted topic templates by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_weighted_topic_template_report(
    title: str,
    items: list[WeightedTopicTemplate],
    clock: Clock,
) -> WeightedTopicTemplateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return WeightedTopicTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class WeightedTopicTemplateDesk:
    """Moves weighted topic templates through their life cycle and keeps a journal of what it did."""

    store: WeightedTopicTemplateStore
    validator: WeightedTopicTemplateValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted topic template {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedTopicTemplateStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted topic template {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedTopicTemplateStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_weighted_topic_template_desk(store: WeightedTopicTemplateStore, clock: Clock) -> WeightedTopicTemplateDesk:
    return WeightedTopicTemplateDesk(
        store=store,
        validator=default_weighted_topic_template_validator(),
        clock=clock,
        journal=[],
    )


def weighted_topic_template_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 75780.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 75780.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_weighted_topic_template_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_weighted_topic_template(score: float) -> str:
    """Names the band a weighted topic template score falls in."""
    if score < 31.4:
        return "ok"
    if score < 47.7:
        return "medium"
    if score < 63.9:
        return "low"
    return "watch"


def weighted_topic_template_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.3
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_tiered_partition_plan_mappings_for_template(
    items: list[TieredPartitionPlanMapping],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_weighted_topic_templates_from_mapping(
    items: list[TieredPartitionPlanMapping],
) -> list[WeightedTopicTemplate]:
    out: list[WeightedTopicTemplate] = []
    for item in items:
        derived = new_weighted_topic_template(item.code + "-draft", item.label())
        out.append(derived)
    return out


def merge_weighted_topic_template(item: WeightedTopicTemplate) -> str:
    return classify_tiered_partition_plan_mapping(item.measured_value())
