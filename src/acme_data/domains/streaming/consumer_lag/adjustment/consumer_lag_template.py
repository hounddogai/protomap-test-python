"""Consumer lag templates: the record, its validation rules, stores, views, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.dead_letter.batch.default_dead_letter_plan import (
    DefaultDeadLetterPlan,
    default_dead_letter_plan_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize, truncate


class ConsumerLagTemplateStatus(StrEnum):
    """Where a consumer lag template is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ConsumerLagTemplate:
    """A consumer lag template. Its code is unique within a tenant."""

    code: str
    name: str
    starts_at: int
    freshness_hours: int
    summary: str
    label: str
    row_count: int
    status: ConsumerLagTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsumerLagTemplateStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ConsumerLagTemplateStatus) -> bool:
        match self.status:
            case ConsumerLagTemplateStatus.NEW:
                return next_ == ConsumerLagTemplateStatus.QUEUED or next_ == ConsumerLagTemplateStatus.RUNNING
            case ConsumerLagTemplateStatus.QUEUED:
                return next_ == ConsumerLagTemplateStatus.RUNNING or next_ == ConsumerLagTemplateStatus.FAILED
            case ConsumerLagTemplateStatus.RUNNING:
                return next_ == ConsumerLagTemplateStatus.FAILED
            case ConsumerLagTemplateStatus.DONE:
                match next_:
                    case ConsumerLagTemplateStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ConsumerLagTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consumer lag template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{'consumer lag template'} {self.code}"

    def net_value(self) -> float:
        return round(float(self.row_count) - float(self.freshness_hours), 2)

    def copy(self) -> ConsumerLagTemplate:
        return ConsumerLagTemplate(
            code=self.code,
            name=self.name,
            starts_at=self.starts_at,
            freshness_hours=self.freshness_hours,
            summary=self.summary,
            label=self.label,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_consumer_lag_template(code: str, name: str) -> ConsumerLagTemplate:
    """Starts a consumer lag template in status new."""
    return ConsumerLagTemplate(
        code=code,
        name=name,
        starts_at=0,
        freshness_hours=0,
        summary="",
        label="",
        row_count=0,
        status=ConsumerLagTemplateStatus.NEW,
    )


class ConsumerLagTemplateRule(Protocol):
    """A rule a consumer lag template must pass. Check returns its problems, or none."""

    def check(self, item: ConsumerLagTemplate) -> list[str]: ...


@dataclass
class ConsumerLagTemplateRequiredCodeRule:
    message: str

    def check(self, item: ConsumerLagTemplate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsumerLagTemplateRequiredSummaryRule:
    message: str

    def check(self, item: ConsumerLagTemplate) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsumerLagTemplateCodeLengthRule:
    max_length: int

    def check(self, item: ConsumerLagTemplate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsumerLagTemplateNameLengthRule:
    max_length: int

    def check(self, item: ConsumerLagTemplate) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsumerLagTemplateAllowedLabelRule:
    allowed: list[str]

    def check(self, item: ConsumerLagTemplate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is inconsistent"]
        return []


@dataclass
class ConsumerLagTemplateValidator:
    """Runs every rule of a consumer lag template."""

    rules: list[ConsumerLagTemplateRule]

    def validate(self, item: ConsumerLagTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ConsumerLagTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsumerLagTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consumer_lag_template_validator() -> ConsumerLagTemplateValidator:
    return ConsumerLagTemplateValidator(
        rules=[ConsumerLagTemplateRequiredCodeRule(message="consumer lag template needs a value"), ConsumerLagTemplateRequiredSummaryRule(message="consumer lag template needs this field"), ConsumerLagTemplateCodeLengthRule(max_length=1000), ConsumerLagTemplateNameLengthRule(max_length=120), ConsumerLagTemplateAllowedLabelRule(allowed=["primary", "strict"])],
    )


class ConsumerLagTemplateStore(Protocol):
    """Keeps consumer lag templates by code."""

    def find(self, code: str) -> ConsumerLagTemplate | None: ...

    def save(self, item: ConsumerLagTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsumerLagTemplate]: ...


@dataclass
class MemoryConsumerLagTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsumerLagTemplate]
    order: list[str]

    def find(self, code: str) -> ConsumerLagTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsumerLagTemplate) -> None:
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

    def list(self) -> list[ConsumerLagTemplate]:
        out: list[ConsumerLagTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consumer_lag_template_store() -> ConsumerLagTemplateStore:
    return MemoryConsumerLagTemplateStore(items={}, order=[])


@dataclass
class CachedConsumerLagTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsumerLagTemplateStore
    entries: dict[str, ConsumerLagTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsumerLagTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsumerLagTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsumerLagTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsumerLagTemplate]:
        return self.inner.list()


def new_cached_consumer_lag_template_store(
    inner: MemoryConsumerLagTemplateStore,
    ttl: int,
    clock: Clock,
) -> ConsumerLagTemplateStore:
    return CachedConsumerLagTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ConsumerLagTemplateQuery:
    """Selects consumer lag templates. Empty fields match all."""

    name: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConsumerLagTemplate) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsumerLagTemplate]) -> list[ConsumerLagTemplate]:
        matched: list[ConsumerLagTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consumer_lag_templates(
    store: ConsumerLagTemplateStore,
    query: ConsumerLagTemplateQuery,
) -> list[ConsumerLagTemplate]:
    return query.apply(store.list())


@dataclass
class ConsumerLagTemplateView:
    """How screens and exports show a consumer lag template."""

    code_text: str
    name: str
    starts_at: str
    freshness_hours: str
    summary_text: str
    label: str
    row_count: str
    status_label: str


def to_consumer_lag_template_view(item: ConsumerLagTemplate) -> ConsumerLagTemplateView:
    return ConsumerLagTemplateView(
        code_text=truncate(item.code, 64),
        name=item.name,
        starts_at=str(item.starts_at),
        freshness_hours=str(item.freshness_hours),
        summary_text=item.summary,
        label=item.label,
        row_count=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_consumer_lag_template_views(items: list[ConsumerLagTemplate]) -> list[ConsumerLagTemplateView]:
    views: list[ConsumerLagTemplateView] = []
    for item in items:
        views.append(to_consumer_lag_template_view(item))
    return views


def sum_consumer_lag_template_view(view: ConsumerLagTemplateView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_row_count = int(view.row_count)
    return float(parsed_starts_at) + float(parsed_freshness_hours) + float(parsed_row_count)


@dataclass
class ConsumerLagTemplateWorkflow:
    """Moves consumer lag templates through their life cycle and keeps a journal of what it did."""

    store: ConsumerLagTemplateStore
    validator: ConsumerLagTemplateValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consumer lag template {code} not found")
        self.validator.require_valid(item)
        item.move_to(ConsumerLagTemplateStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consumer lag template {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ConsumerLagTemplateStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_consumer_lag_template_workflow(
    store: ConsumerLagTemplateStore,
    clock: Clock,
) -> ConsumerLagTemplateWorkflow:
    return ConsumerLagTemplateWorkflow(
        store=store,
        validator=default_consumer_lag_template_validator(),
        clock=clock,
        journal=[],
    )


def normalize_consumer_lag_template_code(code: str) -> str:
    """Puts a consumer lag template code in its canonical CLT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CLT-"):
        return clean
    return f"CLT-{clean.replace(' ', '-')}"


def consumer_lag_template_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 77596.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 77596.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_consumer_lag_template(score: float) -> str:
    """Names the band a consumer lag template score falls in."""
    if score < 58.9:
        return "high"
    if score < 72.0:
        return "low"
    if score < 93.2:
        return "ok"
    if score < 96.4:
        return "critical"
    return "elevated"


def merge_consumer_lag_template_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_default_dead_letter_plans_for_template(items: list[DefaultDeadLetterPlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_consumer_lag_templates_from_plan(items: list[DefaultDeadLetterPlan]) -> list[ConsumerLagTemplate]:
    out: list[ConsumerLagTemplate] = []
    for item in items:
        derived = new_consumer_lag_template(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def derive_consumer_lag_template(item: ConsumerLagTemplate) -> str:
    return default_dead_letter_plan_bucket(item.net_value())
