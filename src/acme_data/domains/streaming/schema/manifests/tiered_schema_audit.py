"""Tiered schema audits: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class TieredSchemaAuditStatus(StrEnum):
    """Where a tiered schema audit is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class TieredSchemaAudit:
    """A tiered schema audit as the schema team keeps it."""

    code: str
    title: str
    maximum: float
    approved: bool
    source: str
    unit: str
    job_id: str
    drift: float
    status: TieredSchemaAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredSchemaAuditStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: TieredSchemaAuditStatus) -> bool:
        match self.status:
            case TieredSchemaAuditStatus.PLANNED:
                return next_ == TieredSchemaAuditStatus.CANCELLED
            case TieredSchemaAuditStatus.SCHEDULED:
                return next_ == TieredSchemaAuditStatus.COMPLETED
            case TieredSchemaAuditStatus.IN_PROGRESS:
                return next_ == TieredSchemaAuditStatus.COMPLETED
            case TieredSchemaAuditStatus.COMPLETED:
                return next_ == TieredSchemaAuditStatus.CANCELLED
        return False

    def move_to(self, next_: TieredSchemaAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered schema audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_exposure(self) -> float:
        return round(self.maximum - self.drift, 2)

    def copy(self) -> TieredSchemaAudit:
        return TieredSchemaAudit(
            code=self.code,
            title=self.title,
            maximum=self.maximum,
            approved=self.approved,
            source=self.source,
            unit=self.unit,
            job_id=self.job_id,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_tiered_schema_audit(code: str, title: str) -> TieredSchemaAudit:
    """Starts a tiered schema audit in status planned."""
    return TieredSchemaAudit(
        code=code,
        title=title,
        maximum=0.0,
        approved=False,
        source="",
        unit="",
        job_id="",
        drift=0.0,
        status=TieredSchemaAuditStatus.PLANNED,
    )


class TieredSchemaAuditRule(Protocol):
    """A rule a tiered schema audit must pass. Check returns its problems, or none."""

    def check(self, item: TieredSchemaAudit) -> list[str]: ...


@dataclass
class TieredSchemaAuditDriftRangeRule:
    min: float
    max: float

    def check(self, item: TieredSchemaAudit) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredSchemaAuditCodePrefixRule:
    prefix: str

    def check(self, item: TieredSchemaAudit) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredSchemaAuditCodeLengthRule:
    max_length: int

    def check(self, item: TieredSchemaAudit) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredSchemaAuditAllowedUnitRule:
    allowed: list[str]

    def check(self, item: TieredSchemaAudit) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.unit) in self.allowed:
            return [f"unit {item.unit} is inconsistent"]
        return []


@dataclass
class TieredSchemaAuditRequiredTitleRule:
    message: str

    def check(self, item: TieredSchemaAudit) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredSchemaAuditRequiredSourceRule:
    message: str

    def check(self, item: TieredSchemaAudit) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredSchemaAuditValidator:
    """Runs every rule of a tiered schema audit."""

    rules: list[TieredSchemaAuditRule]

    def validate(self, item: TieredSchemaAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredSchemaAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredSchemaAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_schema_audit_validator() -> TieredSchemaAuditValidator:
    return TieredSchemaAuditValidator(
        rules=[TieredSchemaAuditDriftRangeRule(min=3.7, max=1056.4), TieredSchemaAuditCodePrefixRule(prefix="X"), TieredSchemaAuditCodeLengthRule(max_length=16), TieredSchemaAuditAllowedUnitRule(allowed=["seasonal", "batched", "batched"]), TieredSchemaAuditRequiredTitleRule(message="tiered schema audit needs a value"), TieredSchemaAuditRequiredSourceRule(message="tiered schema audit needs this field")],
    )


class TieredSchemaAuditStore(Protocol):
    """Keeps tiered schema audits by code."""

    def find(self, code: str) -> TieredSchemaAudit | None: ...

    def save(self, item: TieredSchemaAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredSchemaAudit]: ...


@dataclass
class MemoryTieredSchemaAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredSchemaAudit]
    order: list[str]

    def find(self, code: str) -> TieredSchemaAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredSchemaAudit) -> None:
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

    def list(self) -> list[TieredSchemaAudit]:
        out: list[TieredSchemaAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_schema_audit_store() -> TieredSchemaAuditStore:
    return MemoryTieredSchemaAuditStore(items={}, order=[])


@dataclass
class CachedTieredSchemaAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredSchemaAuditStore
    entries: dict[str, TieredSchemaAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredSchemaAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredSchemaAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredSchemaAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredSchemaAudit]:
        return self.inner.list()


def new_cached_tiered_schema_audit_store(
    inner: MemoryTieredSchemaAuditStore,
    ttl: int,
    clock: Clock,
) -> TieredSchemaAuditStore:
    return CachedTieredSchemaAuditStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TieredSchemaAuditQuery:
    """Selects tiered schema audits. Empty fields match all."""

    source: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredSchemaAudit) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredSchemaAudit]) -> list[TieredSchemaAudit]:
        matched: list[TieredSchemaAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_schema_audits(
    store: TieredSchemaAuditStore,
    query: TieredSchemaAuditQuery,
) -> list[TieredSchemaAudit]:
    return query.apply(store.list())


class TieredSchemaAuditFactor(Protocol):
    """One step of the tiered schema audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredSchemaAudit, value: float) -> float: ...


@dataclass
class PercentTieredSchemaAuditAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredSchemaAudit, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedTieredSchemaAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredSchemaAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredSchemaAuditMaximumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus maximum times {self.weight}"

    def adjust(self, item: TieredSchemaAudit, value: float) -> float:
        return value + item.maximum * self.weight


@dataclass
class SourceTieredSchemaAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: TieredSchemaAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredSchemaAuditEngine:
    """Runs the tiered schema audit steps in order and keeps a trace of each."""

    steps: list[TieredSchemaAuditFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: TieredSchemaAudit) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[TieredSchemaAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_tiered_schema_audit_engine(flags: Registry) -> TieredSchemaAuditEngine:
    return TieredSchemaAuditEngine(
        steps=[PercentTieredSchemaAuditAdjuster(percent=11.0), FlaggedTieredSchemaAuditAdjuster(flags=flags, flag="tiered-schema-audit-lenient", percent=-2.6), TieredSchemaAuditMaximumOffsetAdjuster(weight=1.83), SourceTieredSchemaAuditAdjuster(factors={"south": 0.92})],
        trace=[],
        floor=2.2,
        ceiling=57527.0,
    )


@dataclass
class TieredSchemaAuditView:
    """How screens and exports show a tiered schema audit."""

    code: str
    title: str
    maximum: str
    approved_text: str
    source_text: str
    unit: str
    job_id_text: str
    drift_text: str
    status_label: str


def to_tiered_schema_audit_view(item: TieredSchemaAudit) -> TieredSchemaAuditView:
    return TieredSchemaAuditView(
        code=item.code,
        title=item.title,
        maximum=format(item.maximum, ".2f"),
        approved_text=f"{item.approved}",
        source_text=truncate(item.source, 120),
        unit=item.unit,
        job_id_text=truncate(item.job_id, 40),
        drift_text=format(item.drift, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_schema_audit_views(items: list[TieredSchemaAudit]) -> list[TieredSchemaAuditView]:
    views: list[TieredSchemaAuditView] = []
    for item in items:
        views.append(to_tiered_schema_audit_view(item))
    return views


def sum_tiered_schema_audit_view(view: TieredSchemaAuditView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_drift = float(view.drift_text)
    return parsed_maximum + parsed_drift


@dataclass
class TieredSchemaAuditCoordinator:
    """Moves tiered schema audits through their life cycle and keeps a journal of what it did."""

    store: TieredSchemaAuditStore
    validator: TieredSchemaAuditValidator
    clock: Clock
    journal: list[str]
    engine: TieredSchemaAuditEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered schema audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredSchemaAuditStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered schema audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredSchemaAuditStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered schema audit {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_tiered_schema_audit_coordinator(
    store: TieredSchemaAuditStore,
    clock: Clock,
    flags: Registry,
) -> TieredSchemaAuditCoordinator:
    return TieredSchemaAuditCoordinator(
        store=store,
        validator=default_tiered_schema_audit_validator(),
        clock=clock,
        journal=[],
        engine=default_tiered_schema_audit_engine(flags),
    )


def tiered_schema_audit_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def tiered_schema_audit_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 60337.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 60337.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_tiered_schema_audit_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
