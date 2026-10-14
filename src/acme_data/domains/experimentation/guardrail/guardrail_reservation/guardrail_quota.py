"""Guardrail quotas: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize


class GuardrailQuotaStatus(StrEnum):
    """Where a guardrail quota is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class GuardrailQuota:
    """A guardrail quota as the guardrail team keeps it."""

    code: str
    label: str
    score: float
    schema_version: int
    quantity: int
    external_ref: str
    freshness_hours: int
    contact_email: str
    starts_at: int
    retries: int
    status: GuardrailQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GuardrailQuotaStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: GuardrailQuotaStatus) -> bool:
        match self.status:
            case GuardrailQuotaStatus.PLANNED:
                match next_:
                    case GuardrailQuotaStatus.CANCELLED:
                        return True
                return False
            case GuardrailQuotaStatus.SCHEDULED:
                match next_:
                    case GuardrailQuotaStatus.COMPLETED | GuardrailQuotaStatus.CANCELLED:
                        return True
                return False
            case GuardrailQuotaStatus.IN_PROGRESS:
                match next_:
                    case GuardrailQuotaStatus.CANCELLED:
                        return True
                return False
            case GuardrailQuotaStatus.COMPLETED:
                return next_ == GuardrailQuotaStatus.CANCELLED
        return False

    def move_to(self, next_: GuardrailQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"guardrail quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def adjusted_value(self) -> float:
        return round(float(self.quantity) * float(self.retries), 2)

    def copy(self) -> GuardrailQuota:
        return GuardrailQuota(
            code=self.code,
            label=self.label,
            score=self.score,
            schema_version=self.schema_version,
            quantity=self.quantity,
            external_ref=self.external_ref,
            freshness_hours=self.freshness_hours,
            contact_email=self.contact_email,
            starts_at=self.starts_at,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_guardrail_quota(code: str, label: str) -> GuardrailQuota:
    """Starts a guardrail quota in status planned."""
    return GuardrailQuota(
        code=code,
        label=label,
        score=0.0,
        schema_version=0,
        quantity=0,
        external_ref="",
        freshness_hours=0,
        contact_email="",
        starts_at=0,
        retries=0,
        status=GuardrailQuotaStatus.PLANNED,
    )


class GuardrailQuotaRule(Protocol):
    """A rule a guardrail quota must pass. Check returns its problems, or none."""

    def check(self, item: GuardrailQuota) -> list[str]: ...


@dataclass
class GuardrailQuotaLabelLengthRule:
    max_length: int

    def check(self, item: GuardrailQuota) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GuardrailQuotaScoreRangeRule:
    min: float
    max: float

    def check(self, item: GuardrailQuota) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GuardrailQuotaCodeLengthRule:
    max_length: int

    def check(self, item: GuardrailQuota) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GuardrailQuotaQuantityRangeRule:
    min: int
    max: int

    def check(self, item: GuardrailQuota) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GuardrailQuotaFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: GuardrailQuota) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GuardrailQuotaCodePrefixRule:
    prefix: str

    def check(self, item: GuardrailQuota) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GuardrailQuotaValidator:
    """Runs every rule of a guardrail quota."""

    rules: list[GuardrailQuotaRule]

    def validate(self, item: GuardrailQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GuardrailQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GuardrailQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_guardrail_quota_validator() -> GuardrailQuotaValidator:
    return GuardrailQuotaValidator(
        rules=[GuardrailQuotaLabelLengthRule(max_length=32), GuardrailQuotaScoreRangeRule(min=3.9, max=4609.2), GuardrailQuotaCodeLengthRule(max_length=32), GuardrailQuotaQuantityRangeRule(min=16, max=1000), GuardrailQuotaFreshnessHoursRangeRule(min=255, max=1000), GuardrailQuotaCodePrefixRule(prefix="X")],
    )


class GuardrailQuotaStore(Protocol):
    """Keeps guardrail quotas by code."""

    def find(self, code: str) -> GuardrailQuota | None: ...

    def save(self, item: GuardrailQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GuardrailQuota]: ...


@dataclass
class MemoryGuardrailQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GuardrailQuota]
    order: list[str]

    def find(self, code: str) -> GuardrailQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GuardrailQuota) -> None:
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

    def list(self) -> list[GuardrailQuota]:
        out: list[GuardrailQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_guardrail_quota_store() -> GuardrailQuotaStore:
    return MemoryGuardrailQuotaStore(items={}, order=[])


@dataclass
class CachedGuardrailQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGuardrailQuotaStore
    entries: dict[str, GuardrailQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GuardrailQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GuardrailQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GuardrailQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GuardrailQuota]:
        return self.inner.list()


def new_cached_guardrail_quota_store(
    inner: MemoryGuardrailQuotaStore,
    ttl: int,
    clock: Clock,
) -> GuardrailQuotaStore:
    return CachedGuardrailQuotaStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class GuardrailQuotaQuery:
    """Selects guardrail quotas. Empty fields match all."""

    label: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: GuardrailQuota) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GuardrailQuota]) -> list[GuardrailQuota]:
        matched: list[GuardrailQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_guardrail_quotas(store: GuardrailQuotaStore, query: GuardrailQuotaQuery) -> list[GuardrailQuota]:
    return query.apply(store.list())


class GuardrailQuotaModifier(Protocol):
    """One step of the guardrail quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GuardrailQuota, value: float) -> float: ...


@dataclass
class MinimumGuardrailQuotaAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GuardrailQuota, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class GuardrailQuotaStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: GuardrailQuota, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class PercentGuardrailQuotaAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GuardrailQuota, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapGuardrailQuotaAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GuardrailQuota, value: float) -> float:
        return min(value, self.cap)


@dataclass
class GuardrailQuotaEngine:
    """Runs the guardrail quota steps in order and keeps a trace of each."""

    steps: list[GuardrailQuotaModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: GuardrailQuota) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GuardrailQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_guardrail_quota_engine() -> GuardrailQuotaEngine:
    return GuardrailQuotaEngine(
        steps=[MinimumGuardrailQuotaAdjuster(minimum=20.8), GuardrailQuotaStartsAtOffsetAdjuster(weight=0.41), PercentGuardrailQuotaAdjuster(percent=-21.3), CapGuardrailQuotaAdjuster(cap=20346.0)],
        trace=[],
        floor=2.3,
        ceiling=34812.7,
    )


def merge_guardrail_quota_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def guardrail_quota_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.66
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_guardrail_quota(score: float) -> str:
    """Names the band a guardrail quota score falls in."""
    if score < 38.5:
        return "ok"
    if score < 48.6:
        return "critical"
    return "medium"


def normalize_guardrail_quota_code(code: str) -> str:
    """Puts a guardrail quota code in its canonical GQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GQ-"):
        return clean
    return f"GQ-{clean.replace(' ', '-')}"
