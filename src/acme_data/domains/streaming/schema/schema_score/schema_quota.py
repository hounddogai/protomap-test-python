"""Schema quotas: the record, its validation rules, stores, calculation, views, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.partition_plan.quota.partition_plan_bundle import partition_plan_bundle_weight
from acme_data.domains.streaming.partition_plan.quota.partition_plan_profile import PartitionPlanProfile
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class SchemaQuotaStatus(StrEnum):
    """Where a schema quota is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class SchemaQuota:
    """A schema quota as the schema team keeps it."""

    code: str
    label: str
    window_days: int
    summary: str
    name: str
    phone: str
    accuracy: float
    contact_email: str
    column: str
    status: SchemaQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SchemaQuotaStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: SchemaQuotaStatus) -> bool:
        match self.status:
            case SchemaQuotaStatus.DRAFT:
                return next_ == SchemaQuotaStatus.CLOSED
            case SchemaQuotaStatus.PENDING:
                match next_:
                    case SchemaQuotaStatus.ACTIVE:
                        return True
                return False
            case SchemaQuotaStatus.ACTIVE:
                return next_ == SchemaQuotaStatus.SUSPENDED or next_ == SchemaQuotaStatus.CLOSED
            case SchemaQuotaStatus.SUSPENDED:
                return next_ == SchemaQuotaStatus.CLOSED
        return False

    def move_to(self, next_: SchemaQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schema quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'schema quota'} {self.code}"

    def effective_volume(self) -> float:
        return round(float(self.window_days) - self.accuracy, 2)

    def copy(self) -> SchemaQuota:
        return SchemaQuota(
            code=self.code,
            label=self.label,
            window_days=self.window_days,
            summary=self.summary,
            name=self.name,
            phone=self.phone,
            accuracy=self.accuracy,
            contact_email=self.contact_email,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_schema_quota(code: str, label: str) -> SchemaQuota:
    """Starts a schema quota in status draft."""
    return SchemaQuota(
        code=code,
        label=label,
        window_days=0,
        summary="",
        name="",
        phone="",
        accuracy=0.0,
        contact_email="",
        column="",
        status=SchemaQuotaStatus.DRAFT,
    )


class SchemaQuotaRule(Protocol):
    """A rule a schema quota must pass. Check returns its problems, or none."""

    def check(self, item: SchemaQuota) -> list[str]: ...


@dataclass
class SchemaQuotaCodePrefixRule:
    prefix: str

    def check(self, item: SchemaQuota) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SchemaQuotaCodeLengthRule:
    max_length: int

    def check(self, item: SchemaQuota) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SchemaQuotaWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: SchemaQuota) -> list[str]:
        value = item.window_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"window days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"window days {value} is above {self.max}")
        return problems


@dataclass
class SchemaQuotaRequiredCodeRule:
    message: str

    def check(self, item: SchemaQuota) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SchemaQuotaAllowedContactEmailRule:
    allowed: list[str]

    def check(self, item: SchemaQuota) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.contact_email) in self.allowed:
            return [f"contact email {item.contact_email} is below minimum"]
        return []


@dataclass
class SchemaQuotaValidator:
    """Runs every rule of a schema quota."""

    rules: list[SchemaQuotaRule]

    def validate(self, item: SchemaQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SchemaQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SchemaQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schema_quota_validator() -> SchemaQuotaValidator:
    return SchemaQuotaValidator(
        rules=[SchemaQuotaCodePrefixRule(prefix="REF"), SchemaQuotaCodeLengthRule(max_length=255), SchemaQuotaWindowDaysRangeRule(min=16, max=86400), SchemaQuotaRequiredCodeRule(message="schema quota needs this field"), SchemaQuotaAllowedContactEmailRule(allowed=["strict"])],
    )


class SchemaQuotaStore(Protocol):
    """Keeps schema quotas by code."""

    def find(self, code: str) -> SchemaQuota | None: ...

    def save(self, item: SchemaQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SchemaQuota]: ...


@dataclass
class MemorySchemaQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SchemaQuota]
    order: list[str]

    def find(self, code: str) -> SchemaQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SchemaQuota) -> None:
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

    def list(self) -> list[SchemaQuota]:
        out: list[SchemaQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schema_quota_store() -> SchemaQuotaStore:
    return MemorySchemaQuotaStore(items={}, order=[])


@dataclass
class CachedSchemaQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySchemaQuotaStore
    entries: dict[str, SchemaQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SchemaQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SchemaQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SchemaQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SchemaQuota]:
        return self.inner.list()


def new_cached_schema_quota_store(inner: MemorySchemaQuotaStore, ttl: int, clock: Clock) -> SchemaQuotaStore:
    return CachedSchemaQuotaStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SchemaQuotaQuery:
    """Selects schema quotas. Empty fields match all."""

    label: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: SchemaQuota) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SchemaQuota]) -> list[SchemaQuota]:
        matched: list[SchemaQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schema_quotas(store: SchemaQuotaStore, query: SchemaQuotaQuery) -> list[SchemaQuota]:
    return query.apply(store.list())


class SchemaQuotaFactor(Protocol):
    """One step of the schema quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SchemaQuota, value: float) -> float: ...


@dataclass
class MinimumSchemaQuotaAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SchemaQuota, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SchemaQuotaAccuracyOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus accuracy times {self.weight}"

    def adjust(self, item: SchemaQuota, value: float) -> float:
        return value + item.accuracy * self.weight


@dataclass
class RoundingSchemaQuotaAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SchemaQuota, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SchemaQuotaEngine:
    """Runs the schema quota steps in order and keeps a trace of each."""

    steps: list[SchemaQuotaFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SchemaQuota) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SchemaQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_schema_quota_engine() -> SchemaQuotaEngine:
    return SchemaQuotaEngine(
        steps=[MinimumSchemaQuotaAdjuster(minimum=31.0), SchemaQuotaAccuracyOffsetAdjuster(weight=1.86), RoundingSchemaQuotaAdjuster(step=0.1)],
        trace=[],
        floor=1.4,
        ceiling=33816.1,
    )


@dataclass
class SchemaQuotaView:
    """How screens and exports show a schema quota."""

    code: str
    label: str
    window_days: str
    summary: str
    name_text: str
    phone: str
    accuracy: str
    contact_email: str
    column: str
    status_label: str


def to_schema_quota_view(item: SchemaQuota) -> SchemaQuotaView:
    return SchemaQuotaView(
        code=item.code,
        label=item.label,
        window_days=str(item.window_days),
        summary=item.summary,
        name_text=item.name,
        phone=truncate(item.phone, 40),
        accuracy=format(item.accuracy, ".2f"),
        contact_email=item.contact_email,
        column=item.column,
        status_label=f"{item.status}".upper(),
    )


def to_schema_quota_views(items: list[SchemaQuota]) -> list[SchemaQuotaView]:
    views: list[SchemaQuotaView] = []
    for item in items:
        views.append(to_schema_quota_view(item))
    return views


def sum_schema_quota_view(view: SchemaQuotaView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_accuracy = float(view.accuracy)
    return float(parsed_window_days) + parsed_accuracy


@dataclass
class SchemaQuotaManager:
    """Moves schema quotas through their life cycle and keeps a journal of what it did."""

    store: SchemaQuotaStore
    validator: SchemaQuotaValidator
    clock: Clock
    journal: list[str]
    engine: SchemaQuotaEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(SchemaQuotaStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SchemaQuotaStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema quota {code} not found")
        result = self.engine.compute(item)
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


def new_schema_quota_manager(store: SchemaQuotaStore, clock: Clock) -> SchemaQuotaManager:
    return SchemaQuotaManager(
        store=store,
        validator=default_schema_quota_validator(),
        clock=clock,
        journal=[],
        engine=default_schema_quota_engine(),
    )


def classify_schema_quota(score: float) -> str:
    """Names the band a schema quota score falls in."""
    if score < 27.1:
        return "minimal"
    if score < 51.4:
        return "high"
    if score < 90.0:
        return "elevated"
    return "critical"


def schema_quota_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def summarize_partition_plan_profiles_for_quota(items: list[PartitionPlanProfile]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_schema_quotas_from_profile(items: list[PartitionPlanProfile]) -> list[SchemaQuota]:
    out: list[SchemaQuota] = []
    for item in items:
        derived = new_schema_quota(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def compute_schema_quota(item: SchemaQuota) -> float:
    return partition_plan_bundle_weight(5, True)
