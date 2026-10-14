"""Audit manifests: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AuditManifestStatus(StrEnum):
    """Where a audit manifest is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class AuditManifest:
    """The record of a audit manifest and its current status."""

    code: str
    name: str
    discount: float
    column: str
    model_id: str
    maximum: float
    created_at: int
    grace_days: int
    score: float
    pinned: bool
    status: AuditManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AuditManifestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: AuditManifestStatus) -> bool:
        match self.status:
            case AuditManifestStatus.PLANNED:
                return next_ == AuditManifestStatus.IN_PROGRESS or next_ == AuditManifestStatus.CANCELLED
            case AuditManifestStatus.SCHEDULED:
                match next_:
                    case AuditManifestStatus.CANCELLED:
                        return True
                return False
            case AuditManifestStatus.IN_PROGRESS:
                match next_:
                    case AuditManifestStatus.CANCELLED:
                        return True
                return False
            case AuditManifestStatus.COMPLETED:
                match next_:
                    case AuditManifestStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: AuditManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"audit manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_total(self) -> float:
        return round(self.maximum * float(self.created_at), 2)

    def copy(self) -> AuditManifest:
        return AuditManifest(
            code=self.code,
            name=self.name,
            discount=self.discount,
            column=self.column,
            model_id=self.model_id,
            maximum=self.maximum,
            created_at=self.created_at,
            grace_days=self.grace_days,
            score=self.score,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_audit_manifest(code: str, name: str) -> AuditManifest:
    """Starts a audit manifest in status planned."""
    return AuditManifest(
        code=code,
        name=name,
        discount=0.0,
        column="",
        model_id="",
        maximum=0.0,
        created_at=0,
        grace_days=0,
        score=0.0,
        pinned=False,
        status=AuditManifestStatus.PLANNED,
    )


class AuditManifestRule(Protocol):
    """A rule a audit manifest must pass. Check returns its problems, or none."""

    def check(self, item: AuditManifest) -> list[str]: ...


@dataclass
class AuditManifestRequiredNameRule:
    message: str

    def check(self, item: AuditManifest) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class AuditManifestGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: AuditManifest) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AuditManifestCodePrefixRule:
    prefix: str

    def check(self, item: AuditManifest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AuditManifestNameLengthRule:
    max_length: int

    def check(self, item: AuditManifest) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AuditManifestColumnLengthRule:
    max_length: int

    def check(self, item: AuditManifest) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AuditManifestMaximumRangeRule:
    min: float
    max: float

    def check(self, item: AuditManifest) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AuditManifestValidator:
    """Runs every rule of a audit manifest."""

    rules: list[AuditManifestRule]

    def validate(self, item: AuditManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AuditManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AuditManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_audit_manifest_validator() -> AuditManifestValidator:
    return AuditManifestValidator(
        rules=[AuditManifestRequiredNameRule(message="audit manifest needs this field"), AuditManifestGraceDaysRangeRule(min=32, max=32), AuditManifestCodePrefixRule(prefix="Q"), AuditManifestNameLengthRule(max_length=255), AuditManifestColumnLengthRule(max_length=80), AuditManifestMaximumRangeRule(min=8.5, max=750.9)],
    )


class AuditManifestStore(Protocol):
    """Keeps audit manifests by code."""

    def find(self, code: str) -> AuditManifest | None: ...

    def save(self, item: AuditManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AuditManifest]: ...


@dataclass
class MemoryAuditManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AuditManifest]
    order: list[str]

    def find(self, code: str) -> AuditManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AuditManifest) -> None:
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

    def list(self) -> list[AuditManifest]:
        out: list[AuditManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_audit_manifest_store() -> AuditManifestStore:
    return MemoryAuditManifestStore(items={}, order=[])


@dataclass
class CachedAuditManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAuditManifestStore
    entries: dict[str, AuditManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AuditManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AuditManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AuditManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AuditManifest]:
        return self.inner.list()


def new_cached_audit_manifest_store(inner: MemoryAuditManifestStore, ttl: int, clock: Clock) -> AuditManifestStore:
    return CachedAuditManifestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AuditManifestQuery:
    """Selects audit manifests. Empty fields match all."""

    name: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: AuditManifest) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AuditManifest]) -> list[AuditManifest]:
        matched: list[AuditManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_audit_manifests(store: AuditManifestStore, query: AuditManifestQuery) -> list[AuditManifest]:
    return query.apply(store.list())


class AuditManifestStep(Protocol):
    """One step of the audit manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AuditManifest, value: float) -> float: ...


@dataclass
class MinimumAuditManifestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AuditManifest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class NameAuditManifestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: AuditManifest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapAuditManifestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AuditManifest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentAuditManifestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AuditManifest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedAuditManifestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AuditManifest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingAuditManifestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AuditManifest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class AuditManifestEngine:
    """Runs the audit manifest steps in order and keeps a trace of each."""

    steps: list[AuditManifestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AuditManifest) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AuditManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_audit_manifest_engine(flags: Registry) -> AuditManifestEngine:
    return AuditManifestEngine(
        steps=[MinimumAuditManifestAdjuster(minimum=21.8), NameAuditManifestAdjuster(factors={"central": 1.39, "retail": 1.32}), CapAuditManifestAdjuster(cap=887.0), PercentAuditManifestAdjuster(percent=6.4), FlaggedAuditManifestAdjuster(flags=flags, flag="audit-manifest-default", percent=2.2), RoundingAuditManifestAdjuster(step=1.0)],
        trace=[],
        floor=1.8,
        ceiling=3913.1,
    )


@dataclass
class AuditManifestView:
    """How screens and exports show a audit manifest."""

    code: str
    name: str
    discount: str
    column: str
    model_id_text: str
    maximum: str
    created_at: str
    grace_days: str
    score: str
    pinned_text: str
    status_label: str


def to_audit_manifest_view(item: AuditManifest) -> AuditManifestView:
    return AuditManifestView(
        code=item.code,
        name=truncate(item.name, 64),
        discount=format(item.discount, ".2f"),
        column=truncate(item.column, 80),
        model_id_text=truncate(item.model_id, 64),
        maximum=format(item.maximum, ".2f"),
        created_at=str(item.created_at),
        grace_days=str(item.grace_days),
        score=format(item.score, ".2f"),
        pinned_text=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_audit_manifest_views(items: list[AuditManifest]) -> list[AuditManifestView]:
    views: list[AuditManifestView] = []
    for item in items:
        views.append(to_audit_manifest_view(item))
    return views


def sum_audit_manifest_view(view: AuditManifestView) -> float:
    parsed_discount = float(view.discount)
    parsed_maximum = float(view.maximum)
    parsed_created_at = int(view.created_at)
    return parsed_discount + parsed_maximum + float(parsed_created_at)


@dataclass
class AuditManifestReport:
    """Totals of audit manifests by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_audit_manifest_report(title: str, items: list[AuditManifest], clock: Clock) -> AuditManifestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return AuditManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AuditManifestWorkflow:
    """Moves audit manifests through their life cycle and keeps a journal of what it did."""

    store: AuditManifestStore
    validator: AuditManifestValidator
    clock: Clock
    journal: list[str]
    engine: AuditManifestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"audit manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(AuditManifestStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"audit manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AuditManifestStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"audit manifest {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_audit_manifest_workflow(store: AuditManifestStore, clock: Clock, flags: Registry) -> AuditManifestWorkflow:
    return AuditManifestWorkflow(
        store=store,
        validator=default_audit_manifest_validator(),
        clock=clock,
        journal=[],
        engine=default_audit_manifest_engine(flags),
    )


def audit_manifest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def merge_audit_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
