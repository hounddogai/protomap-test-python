"""Scheduled schema audits: the record, its validation rules, stores, calculation, views, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.replay.replay_manifest.legacy_replay_bundle import LegacyReplayBundle
from acme_data.domains.streaming.replay.replay_manifest.regional_replay_profile import (
    regional_replay_profile_weight,
)
from acme_data.domains.streaming.topic.draft.seasonal_topic_draft import classify_seasonal_topic_draft
from acme_data.domains.streaming.topic.draft.weighted_topic_manifest import WeightedTopicManifest
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class ScheduledSchemaAuditStatus(StrEnum):
    """Where a scheduled schema audit is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ScheduledSchemaAudit:
    """The record of a scheduled schema audit and its current status."""

    code: str
    title: str
    region: str
    limit: int
    visible: bool
    status: ScheduledSchemaAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledSchemaAuditStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledSchemaAuditStatus) -> bool:
        match self.status:
            case ScheduledSchemaAuditStatus.CREATED:
                return next_ == ScheduledSchemaAuditStatus.VALIDATED
            case ScheduledSchemaAuditStatus.VALIDATED:
                return next_ == ScheduledSchemaAuditStatus.PUBLISHED or next_ == ScheduledSchemaAuditStatus.RETIRED
            case ScheduledSchemaAuditStatus.PUBLISHED:
                return next_ == ScheduledSchemaAuditStatus.RETIRED
        return False

    def move_to(self, next_: ScheduledSchemaAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled schema audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'scheduled schema audit'} {self.code}"

    def measured_value(self) -> float:
        return float(self.limit)

    def copy(self) -> ScheduledSchemaAudit:
        return ScheduledSchemaAudit(
            code=self.code,
            title=self.title,
            region=self.region,
            limit=self.limit,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_scheduled_schema_audit(code: str, title: str) -> ScheduledSchemaAudit:
    """Starts a scheduled schema audit in status created."""
    return ScheduledSchemaAudit(
        code=code,
        title=title,
        region="",
        limit=0,
        visible=False,
        status=ScheduledSchemaAuditStatus.CREATED,
    )


class ScheduledSchemaAuditRule(Protocol):
    """A rule a scheduled schema audit must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledSchemaAudit) -> list[str]: ...


@dataclass
class ScheduledSchemaAuditRequiredCodeRule:
    message: str

    def check(self, item: ScheduledSchemaAudit) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledSchemaAuditVisibleGuardRule:
    limit: int

    def check(self, item: ScheduledSchemaAudit) -> list[str]:
        if item.visible and item.limit > self.limit:
            return [f"limit {item.limit} exceeds {self.limit} while visible"]
        return []


@dataclass
class ScheduledSchemaAuditAllowedRegionRule:
    allowed: list[str]

    def check(self, item: ScheduledSchemaAudit) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.region) in self.allowed:
            return [f"region {item.region} is too long"]
        return []


@dataclass
class ScheduledSchemaAuditValidator:
    """Runs every rule of a scheduled schema audit."""

    rules: list[ScheduledSchemaAuditRule]

    def validate(self, item: ScheduledSchemaAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledSchemaAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledSchemaAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_schema_audit_validator() -> ScheduledSchemaAuditValidator:
    return ScheduledSchemaAuditValidator(
        rules=[ScheduledSchemaAuditRequiredCodeRule(message="scheduled schema audit needs this field"), ScheduledSchemaAuditVisibleGuardRule(limit=1000), ScheduledSchemaAuditAllowedRegionRule(allowed=[])],
    )


class ScheduledSchemaAuditStore(Protocol):
    """Keeps scheduled schema audits by code."""

    def find(self, code: str) -> ScheduledSchemaAudit | None: ...

    def save(self, item: ScheduledSchemaAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledSchemaAudit]: ...


@dataclass
class MemoryScheduledSchemaAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledSchemaAudit]
    order: list[str]

    def find(self, code: str) -> ScheduledSchemaAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledSchemaAudit) -> None:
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

    def list(self) -> list[ScheduledSchemaAudit]:
        out: list[ScheduledSchemaAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_schema_audit_store() -> ScheduledSchemaAuditStore:
    return MemoryScheduledSchemaAuditStore(items={}, order=[])


@dataclass
class CachedScheduledSchemaAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledSchemaAuditStore
    entries: dict[str, ScheduledSchemaAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledSchemaAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledSchemaAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledSchemaAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledSchemaAudit]:
        return self.inner.list()


def new_cached_scheduled_schema_audit_store(
    inner: MemoryScheduledSchemaAuditStore,
    ttl: int,
    clock: Clock,
) -> ScheduledSchemaAuditStore:
    return CachedScheduledSchemaAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledSchemaAuditQuery:
    """Selects scheduled schema audits. Empty fields match all."""

    region: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledSchemaAudit) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledSchemaAudit]) -> list[ScheduledSchemaAudit]:
        matched: list[ScheduledSchemaAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_schema_audits(
    store: ScheduledSchemaAuditStore,
    query: ScheduledSchemaAuditQuery,
) -> list[ScheduledSchemaAudit]:
    return query.apply(store.list())


class ScheduledSchemaAuditAdjuster(Protocol):
    """One step of the scheduled schema audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledSchemaAudit, value: float) -> float: ...


@dataclass
class TieredScheduledSchemaAuditAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledSchemaAudit, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RegionScheduledSchemaAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: ScheduledSchemaAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentScheduledSchemaAuditAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledSchemaAudit, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedScheduledSchemaAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledSchemaAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledSchemaAuditEngine:
    """Runs the scheduled schema audit steps in order and keeps a trace of each."""

    steps: list[ScheduledSchemaAuditAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ScheduledSchemaAudit) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[ScheduledSchemaAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_scheduled_schema_audit_engine(flags: Registry) -> ScheduledSchemaAuditEngine:
    return ScheduledSchemaAuditEngine(
        steps=[TieredScheduledSchemaAuditAdjuster(bounds=[2016.0, 3939.0], rates=[1.04, 0.97]), RegionScheduledSchemaAuditAdjuster(factors={"south": 0.79, "west": 1.2, "north": 1.27}), PercentScheduledSchemaAuditAdjuster(percent=-2.4), FlaggedScheduledSchemaAuditAdjuster(flags=flags, flag="scheduled-schema-audit-lenient", percent=6.6)],
        trace=[],
        floor=2.2,
        ceiling=94901.7,
    )


@dataclass
class ScheduledSchemaAuditView:
    """How screens and exports show a scheduled schema audit."""

    code: str
    title_text: str
    region: str
    limit: str
    visible: str
    status_label: str


def to_scheduled_schema_audit_view(item: ScheduledSchemaAudit) -> ScheduledSchemaAuditView:
    return ScheduledSchemaAuditView(
        code=item.code,
        title_text=truncate(item.title, 80),
        region=item.region,
        limit=str(item.limit),
        visible=f"{item.visible}",
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_schema_audit_views(items: list[ScheduledSchemaAudit]) -> list[ScheduledSchemaAuditView]:
    views: list[ScheduledSchemaAuditView] = []
    for item in items:
        views.append(to_scheduled_schema_audit_view(item))
    return views


def sum_scheduled_schema_audit_view(view: ScheduledSchemaAuditView) -> float:
    parsed_limit = int(view.limit)
    return float(parsed_limit)


@dataclass
class ScheduledSchemaAuditWorkflow:
    """Moves scheduled schema audits through their life cycle and keeps a journal of what it did."""

    store: ScheduledSchemaAuditStore
    validator: ScheduledSchemaAuditValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledSchemaAuditEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled schema audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledSchemaAuditStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled schema audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledSchemaAuditStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled schema audit {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_scheduled_schema_audit_workflow(
    store: ScheduledSchemaAuditStore,
    clock: Clock,
    flags: Registry,
) -> ScheduledSchemaAuditWorkflow:
    return ScheduledSchemaAuditWorkflow(
        store=store,
        validator=default_scheduled_schema_audit_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_schema_audit_engine(flags),
    )


def scheduled_schema_audit_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.83
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def scheduled_schema_audit_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 26499.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 26499.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_weighted_topic_manifests_for_audit(items: list[WeightedTopicManifest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_scheduled_schema_audits_from_manifest(items: list[WeightedTopicManifest]) -> list[ScheduledSchemaAudit]:
    out: list[ScheduledSchemaAudit] = []
    for item in items:
        derived = new_scheduled_schema_audit(item.code + "-copy", item.label())
        out.append(derived)
    return out


def balance_scheduled_schema_audit(item: ScheduledSchemaAudit) -> str:
    return classify_seasonal_topic_draft(item.measured_value())


def summarize_legacy_replay_bundles_for_audit(items: list[LegacyReplayBundle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_scheduled_schema_audits_from_bundle(items: list[LegacyReplayBundle]) -> list[ScheduledSchemaAudit]:
    out: list[ScheduledSchemaAudit] = []
    for item in items:
        derived = new_scheduled_schema_audit(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def project_scheduled_schema_audit(item: ScheduledSchemaAudit) -> float:
    return regional_replay_profile_weight(4, True)
