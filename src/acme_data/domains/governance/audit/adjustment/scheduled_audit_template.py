"""Scheduled audit templates: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.audit.default_audit_manifest.capped_audit_manifest import (
    CappedAuditManifest,
    capped_audit_manifest_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class ScheduledAuditTemplateStatus(StrEnum):
    """Where a scheduled audit template is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ScheduledAuditTemplate:
    """A scheduled audit template as the audit team keeps it."""

    code: str
    name: str
    column: str
    duration_minutes: int
    model_id: str
    reviewer: str
    status: ScheduledAuditTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledAuditTemplateStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ScheduledAuditTemplateStatus) -> bool:
        match self.status:
            case ScheduledAuditTemplateStatus.DRAFT:
                match next_:
                    case ScheduledAuditTemplateStatus.CLOSED:
                        return True
                return False
            case ScheduledAuditTemplateStatus.PENDING:
                match next_:
                    case ScheduledAuditTemplateStatus.ACTIVE | ScheduledAuditTemplateStatus.SUSPENDED:
                        return True
                return False
            case ScheduledAuditTemplateStatus.ACTIVE:
                match next_:
                    case ScheduledAuditTemplateStatus.SUSPENDED | ScheduledAuditTemplateStatus.CLOSED:
                        return True
                return False
            case ScheduledAuditTemplateStatus.SUSPENDED:
                return next_ == ScheduledAuditTemplateStatus.CLOSED
        return False

    def move_to(self, next_: ScheduledAuditTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled audit template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'scheduled audit template'} {self.code}"

    def measured_value(self) -> float:
        return float(self.duration_minutes)

    def copy(self) -> ScheduledAuditTemplate:
        return ScheduledAuditTemplate(
            code=self.code,
            name=self.name,
            column=self.column,
            duration_minutes=self.duration_minutes,
            model_id=self.model_id,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_scheduled_audit_template(code: str, name: str) -> ScheduledAuditTemplate:
    """Starts a scheduled audit template in status draft."""
    return ScheduledAuditTemplate(
        code=code,
        name=name,
        column="",
        duration_minutes=0,
        model_id="",
        reviewer="",
        status=ScheduledAuditTemplateStatus.DRAFT,
    )


class ScheduledAuditTemplateRule(Protocol):
    """A rule a scheduled audit template must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledAuditTemplate) -> list[str]: ...


@dataclass
class ScheduledAuditTemplateCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledAuditTemplate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledAuditTemplateRequiredNameRule:
    message: str

    def check(self, item: ScheduledAuditTemplate) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledAuditTemplateAllowedNameRule:
    allowed: list[str]

    def check(self, item: ScheduledAuditTemplate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is expired"]
        return []


@dataclass
class ScheduledAuditTemplateValidator:
    """Runs every rule of a scheduled audit template."""

    rules: list[ScheduledAuditTemplateRule]

    def validate(self, item: ScheduledAuditTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledAuditTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledAuditTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_audit_template_validator() -> ScheduledAuditTemplateValidator:
    return ScheduledAuditTemplateValidator(
        rules=[ScheduledAuditTemplateCodePrefixRule(prefix="ACM"), ScheduledAuditTemplateRequiredNameRule(message="scheduled audit template needs a value"), ScheduledAuditTemplateAllowedNameRule(allowed=[])],
    )


class ScheduledAuditTemplateStore(Protocol):
    """Keeps scheduled audit templates by code."""

    def find(self, code: str) -> ScheduledAuditTemplate | None: ...

    def save(self, item: ScheduledAuditTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledAuditTemplate]: ...


@dataclass
class MemoryScheduledAuditTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledAuditTemplate]
    order: list[str]

    def find(self, code: str) -> ScheduledAuditTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledAuditTemplate) -> None:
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

    def list(self) -> list[ScheduledAuditTemplate]:
        out: list[ScheduledAuditTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_audit_template_store() -> ScheduledAuditTemplateStore:
    return MemoryScheduledAuditTemplateStore(items={}, order=[])


@dataclass
class CachedScheduledAuditTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledAuditTemplateStore
    entries: dict[str, ScheduledAuditTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledAuditTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledAuditTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledAuditTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledAuditTemplate]:
        return self.inner.list()


def new_cached_scheduled_audit_template_store(
    inner: MemoryScheduledAuditTemplateStore,
    ttl: int,
    clock: Clock,
) -> ScheduledAuditTemplateStore:
    return CachedScheduledAuditTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledAuditTemplateQuery:
    """Selects scheduled audit templates. Empty fields match all."""

    name: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledAuditTemplate) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledAuditTemplate]) -> list[ScheduledAuditTemplate]:
        matched: list[ScheduledAuditTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_audit_templates(
    store: ScheduledAuditTemplateStore,
    query: ScheduledAuditTemplateQuery,
) -> list[ScheduledAuditTemplate]:
    return query.apply(store.list())


class ScheduledAuditTemplateAdjuster(Protocol):
    """One step of the scheduled audit template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledAuditTemplate, value: float) -> float: ...


@dataclass
class MinimumScheduledAuditTemplateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledAuditTemplate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingScheduledAuditTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledAuditTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredScheduledAuditTemplateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledAuditTemplate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ScheduledAuditTemplateDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: ScheduledAuditTemplate, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class ScheduledAuditTemplateEngine:
    """Runs the scheduled audit template steps in order and keeps a trace of each."""

    steps: list[ScheduledAuditTemplateAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ScheduledAuditTemplate) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledAuditTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_scheduled_audit_template_engine() -> ScheduledAuditTemplateEngine:
    return ScheduledAuditTemplateEngine(
        steps=[MinimumScheduledAuditTemplateAdjuster(minimum=25.8), RoundingScheduledAuditTemplateAdjuster(step=5.0), TieredScheduledAuditTemplateAdjuster(bounds=[3286.0, 4729.0, 8392.0, 8614.0], rates=[1.09, 0.98, 1.1, 1.14]), ScheduledAuditTemplateDurationMinutesOffsetAdjuster(weight=1.33)],
        trace=[],
        floor=1.1,
        ceiling=77644.3,
    )


@dataclass
class ScheduledAuditTemplateDesk:
    """Moves scheduled audit templates through their life cycle and keeps a journal of what it did."""

    store: ScheduledAuditTemplateStore
    validator: ScheduledAuditTemplateValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledAuditTemplateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled audit template {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledAuditTemplateStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled audit template {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledAuditTemplateStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled audit template {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_scheduled_audit_template_desk(
    store: ScheduledAuditTemplateStore,
    clock: Clock,
) -> ScheduledAuditTemplateDesk:
    return ScheduledAuditTemplateDesk(
        store=store,
        validator=default_scheduled_audit_template_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_audit_template_engine(),
    )


def merge_scheduled_audit_template_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def scheduled_audit_template_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def scheduled_audit_template_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.2
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_scheduled_audit_template(score: float) -> str:
    """Names the band a scheduled audit template score falls in."""
    if score < 2.3:
        return "low"
    if score < 49.7:
        return "minimal"
    if score < 79.3:
        return "watch"
    return "elevated"


def summarize_capped_audit_manifests_for_template(items: list[CappedAuditManifest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_scheduled_audit_templates_from_manifest(
    items: list[CappedAuditManifest],
) -> list[ScheduledAuditTemplate]:
    out: list[ScheduledAuditTemplate] = []
    for item in items:
        derived = new_scheduled_audit_template(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def assign_scheduled_audit_template(item: ScheduledAuditTemplate) -> float:
    return capped_audit_manifest_weight(2, True)
