"""Weighted audit templates: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class WeightedAuditTemplateStatus(StrEnum):
    """Where a weighted audit template is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class WeightedAuditTemplate:
    """One weighted audit template, with what the planners need to act on it."""

    code: str
    label: str
    schema_version: int
    quantity: int
    dataset_id: str
    budget: float
    accuracy: float
    updated_at: int
    timezone: str
    margin: float
    expires_at: int
    status: WeightedAuditTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedAuditTemplateStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: WeightedAuditTemplateStatus) -> bool:
        match self.status:
            case WeightedAuditTemplateStatus.OPEN:
                return next_ == WeightedAuditTemplateStatus.IN_REVIEW or next_ == WeightedAuditTemplateStatus.ARCHIVED
            case WeightedAuditTemplateStatus.IN_REVIEW:
                match next_:
                    case WeightedAuditTemplateStatus.RESOLVED | WeightedAuditTemplateStatus.ARCHIVED:
                        return True
                return False
            case WeightedAuditTemplateStatus.RESOLVED:
                return next_ == WeightedAuditTemplateStatus.ARCHIVED
            case WeightedAuditTemplateStatus.REOPENED:
                return next_ == WeightedAuditTemplateStatus.ARCHIVED
        return False

    def move_to(self, next_: WeightedAuditTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted audit template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def effective_exposure(self) -> float:
        return round(float(self.schema_version) + float(self.quantity), 2)

    def copy(self) -> WeightedAuditTemplate:
        return WeightedAuditTemplate(
            code=self.code,
            label=self.label,
            schema_version=self.schema_version,
            quantity=self.quantity,
            dataset_id=self.dataset_id,
            budget=self.budget,
            accuracy=self.accuracy,
            updated_at=self.updated_at,
            timezone=self.timezone,
            margin=self.margin,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_weighted_audit_template(code: str, label: str) -> WeightedAuditTemplate:
    """Starts a weighted audit template in status open."""
    return WeightedAuditTemplate(
        code=code,
        label=label,
        schema_version=0,
        quantity=0,
        dataset_id="",
        budget=0.0,
        accuracy=0.0,
        updated_at=0,
        timezone="",
        margin=0.0,
        expires_at=0,
        status=WeightedAuditTemplateStatus.OPEN,
    )


class WeightedAuditTemplateRule(Protocol):
    """A rule a weighted audit template must pass. Check returns its problems, or none."""

    def check(self, item: WeightedAuditTemplate) -> list[str]: ...


@dataclass
class WeightedAuditTemplateLabelLengthRule:
    max_length: int

    def check(self, item: WeightedAuditTemplate) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedAuditTemplateRequiredCodeRule:
    message: str

    def check(self, item: WeightedAuditTemplate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedAuditTemplateCodeLengthRule:
    max_length: int

    def check(self, item: WeightedAuditTemplate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedAuditTemplateQuantityRangeRule:
    min: int
    max: int

    def check(self, item: WeightedAuditTemplate) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedAuditTemplateRequiredTimezoneRule:
    message: str

    def check(self, item: WeightedAuditTemplate) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedAuditTemplateAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: WeightedAuditTemplate) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedAuditTemplateValidator:
    """Runs every rule of a weighted audit template."""

    rules: list[WeightedAuditTemplateRule]

    def validate(self, item: WeightedAuditTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedAuditTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedAuditTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_audit_template_validator() -> WeightedAuditTemplateValidator:
    return WeightedAuditTemplateValidator(
        rules=[WeightedAuditTemplateLabelLengthRule(max_length=80), WeightedAuditTemplateRequiredCodeRule(message="weighted audit template needs a value"), WeightedAuditTemplateCodeLengthRule(max_length=16), WeightedAuditTemplateQuantityRangeRule(min=64, max=1000), WeightedAuditTemplateRequiredTimezoneRule(message="weighted audit template needs an entry"), WeightedAuditTemplateAccuracyRangeRule(min=1.1, max=2078.6)],
    )


class WeightedAuditTemplateStore(Protocol):
    """Keeps weighted audit templates by code."""

    def find(self, code: str) -> WeightedAuditTemplate | None: ...

    def save(self, item: WeightedAuditTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedAuditTemplate]: ...


@dataclass
class MemoryWeightedAuditTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedAuditTemplate]
    order: list[str]

    def find(self, code: str) -> WeightedAuditTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedAuditTemplate) -> None:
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

    def list(self) -> list[WeightedAuditTemplate]:
        out: list[WeightedAuditTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_audit_template_store() -> WeightedAuditTemplateStore:
    return MemoryWeightedAuditTemplateStore(items={}, order=[])


@dataclass
class CachedWeightedAuditTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedAuditTemplateStore
    entries: dict[str, WeightedAuditTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedAuditTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedAuditTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedAuditTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedAuditTemplate]:
        return self.inner.list()


def new_cached_weighted_audit_template_store(
    inner: MemoryWeightedAuditTemplateStore,
    ttl: int,
    clock: Clock,
) -> WeightedAuditTemplateStore:
    return CachedWeightedAuditTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedAuditTemplateQuery:
    """Selects weighted audit templates. Empty fields match all."""

    label: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedAuditTemplate) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedAuditTemplate]) -> list[WeightedAuditTemplate]:
        matched: list[WeightedAuditTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_audit_templates(
    store: WeightedAuditTemplateStore,
    query: WeightedAuditTemplateQuery,
) -> list[WeightedAuditTemplate]:
    return query.apply(store.list())


class WeightedAuditTemplateAdjuster(Protocol):
    """One step of the weighted audit template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedAuditTemplate, value: float) -> float: ...


@dataclass
class PercentWeightedAuditTemplateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedAuditTemplate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedWeightedAuditTemplateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedAuditTemplate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingWeightedAuditTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedAuditTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class WeightedAuditTemplateEngine:
    """Runs the weighted audit template steps in order and keeps a trace of each."""

    steps: list[WeightedAuditTemplateAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: WeightedAuditTemplate) -> float:
        current = item.effective_exposure()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedAuditTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_weighted_audit_template_engine(flags: Registry) -> WeightedAuditTemplateEngine:
    return WeightedAuditTemplateEngine(
        steps=[PercentWeightedAuditTemplateAdjuster(percent=16.5), FlaggedWeightedAuditTemplateAdjuster(flags=flags, flag="weighted-audit-template-fallback", percent=-1.2), RoundingWeightedAuditTemplateAdjuster(step=0.25)],
        trace=[],
        floor=3.7,
        ceiling=86626.7,
    )


@dataclass
class WeightedAuditTemplateView:
    """How screens and exports show a weighted audit template."""

    code: str
    label_text: str
    schema_version_text: str
    quantity_text: str
    dataset_id: str
    budget: str
    accuracy: str
    updated_at: str
    timezone: str
    margin_text: str
    expires_at_text: str
    status_label: str


def to_weighted_audit_template_view(item: WeightedAuditTemplate) -> WeightedAuditTemplateView:
    return WeightedAuditTemplateView(
        code=item.code,
        label_text=truncate(item.label, 64),
        schema_version_text=str(item.schema_version),
        quantity_text=str(item.quantity),
        dataset_id=truncate(item.dataset_id, 120),
        budget=format(item.budget, ".2f"),
        accuracy=format(item.accuracy, ".2f"),
        updated_at=str(item.updated_at),
        timezone=item.timezone,
        margin_text=format(item.margin, ".2f"),
        expires_at_text=str(item.expires_at),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_audit_template_views(items: list[WeightedAuditTemplate]) -> list[WeightedAuditTemplateView]:
    views: list[WeightedAuditTemplateView] = []
    for item in items:
        views.append(to_weighted_audit_template_view(item))
    return views


def sum_weighted_audit_template_view(view: WeightedAuditTemplateView) -> float:
    parsed_schema_version = int(view.schema_version_text)
    parsed_quantity = int(view.quantity_text)
    parsed_budget = float(view.budget)
    return float(parsed_schema_version) + float(parsed_quantity) + parsed_budget


@dataclass
class WeightedAuditTemplateCoordinator:
    """Moves weighted audit templates through their life cycle and keeps a journal of what it did."""

    store: WeightedAuditTemplateStore
    validator: WeightedAuditTemplateValidator
    clock: Clock
    journal: list[str]
    engine: WeightedAuditTemplateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted audit template {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedAuditTemplateStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted audit template {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedAuditTemplateStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted audit template {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_weighted_audit_template_coordinator(
    store: WeightedAuditTemplateStore,
    clock: Clock,
    flags: Registry,
) -> WeightedAuditTemplateCoordinator:
    return WeightedAuditTemplateCoordinator(
        store=store,
        validator=default_weighted_audit_template_validator(),
        clock=clock,
        journal=[],
        engine=default_weighted_audit_template_engine(flags),
    )


def merge_weighted_audit_template_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_weighted_audit_template() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-audit-template")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def weighted_audit_template_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def weighted_audit_template_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600
