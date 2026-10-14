"""Dead letter quotas: the record, its validation rules, stores, calculation, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.schema.budget.weighted_schema_assignment import (
    WeightedSchemaAssignment,
    normalize_weighted_schema_assignment_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class DeadLetterQuotaStatus(StrEnum):
    """Where a dead letter quota is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class DeadLetterQuota:
    """A dead letter quota. Its code is unique within a tenant."""

    code: str
    name: str
    ratio: float
    version: int
    country: str
    status: DeadLetterQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeadLetterQuotaStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: DeadLetterQuotaStatus) -> bool:
        match self.status:
            case DeadLetterQuotaStatus.DRAFT:
                match next_:
                    case DeadLetterQuotaStatus.CLOSED:
                        return True
                return False
            case DeadLetterQuotaStatus.PENDING:
                match next_:
                    case DeadLetterQuotaStatus.CLOSED:
                        return True
                return False
            case DeadLetterQuotaStatus.ACTIVE:
                match next_:
                    case DeadLetterQuotaStatus.CLOSED:
                        return True
                return False
            case DeadLetterQuotaStatus.SUSPENDED:
                match next_:
                    case DeadLetterQuotaStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: DeadLetterQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dead letter quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def projected_load(self) -> float:
        return round(float(self.version) * self.ratio, 2)

    def copy(self) -> DeadLetterQuota:
        return DeadLetterQuota(
            code=self.code,
            name=self.name,
            ratio=self.ratio,
            version=self.version,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_dead_letter_quota(code: str, name: str) -> DeadLetterQuota:
    """Starts a dead letter quota in status draft."""
    return DeadLetterQuota(
        code=code,
        name=name,
        ratio=0.0,
        version=0,
        country="",
        status=DeadLetterQuotaStatus.DRAFT,
    )


class DeadLetterQuotaRule(Protocol):
    """A rule a dead letter quota must pass. Check returns its problems, or none."""

    def check(self, item: DeadLetterQuota) -> list[str]: ...


@dataclass
class DeadLetterQuotaRequiredCodeRule:
    message: str

    def check(self, item: DeadLetterQuota) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DeadLetterQuotaCodePrefixRule:
    prefix: str

    def check(self, item: DeadLetterQuota) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DeadLetterQuotaRequiredCountryRule:
    message: str

    def check(self, item: DeadLetterQuota) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class DeadLetterQuotaAllowedNameRule:
    allowed: list[str]

    def check(self, item: DeadLetterQuota) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is not allowed"]
        return []


@dataclass
class DeadLetterQuotaNameLengthRule:
    max_length: int

    def check(self, item: DeadLetterQuota) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeadLetterQuotaValidator:
    """Runs every rule of a dead letter quota."""

    rules: list[DeadLetterQuotaRule]

    def validate(self, item: DeadLetterQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DeadLetterQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeadLetterQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dead_letter_quota_validator() -> DeadLetterQuotaValidator:
    return DeadLetterQuotaValidator(
        rules=[DeadLetterQuotaRequiredCodeRule(message="dead letter quota needs a value"), DeadLetterQuotaCodePrefixRule(prefix="X"), DeadLetterQuotaRequiredCountryRule(message="dead letter quota needs an entry"), DeadLetterQuotaAllowedNameRule(allowed=["rolling"]), DeadLetterQuotaNameLengthRule(max_length=255)],
    )


class DeadLetterQuotaStore(Protocol):
    """Keeps dead letter quotas by code."""

    def find(self, code: str) -> DeadLetterQuota | None: ...

    def save(self, item: DeadLetterQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeadLetterQuota]: ...


@dataclass
class MemoryDeadLetterQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeadLetterQuota]
    order: list[str]

    def find(self, code: str) -> DeadLetterQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeadLetterQuota) -> None:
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

    def list(self) -> list[DeadLetterQuota]:
        out: list[DeadLetterQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dead_letter_quota_store() -> DeadLetterQuotaStore:
    return MemoryDeadLetterQuotaStore(items={}, order=[])


@dataclass
class CachedDeadLetterQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeadLetterQuotaStore
    entries: dict[str, DeadLetterQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeadLetterQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeadLetterQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeadLetterQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeadLetterQuota]:
        return self.inner.list()


def new_cached_dead_letter_quota_store(
    inner: MemoryDeadLetterQuotaStore,
    ttl: int,
    clock: Clock,
) -> DeadLetterQuotaStore:
    return CachedDeadLetterQuotaStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DeadLetterQuotaQuery:
    """Selects dead letter quotas. Empty fields match all."""

    country: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: DeadLetterQuota) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeadLetterQuota]) -> list[DeadLetterQuota]:
        matched: list[DeadLetterQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dead_letter_quotas(store: DeadLetterQuotaStore, query: DeadLetterQuotaQuery) -> list[DeadLetterQuota]:
    return query.apply(store.list())


class DeadLetterQuotaAdjuster(Protocol):
    """One step of the dead letter quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeadLetterQuota, value: float) -> float: ...


@dataclass
class RoundingDeadLetterQuotaAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DeadLetterQuota, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumDeadLetterQuotaAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DeadLetterQuota, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentDeadLetterQuotaAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DeadLetterQuota, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CountryDeadLetterQuotaAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: DeadLetterQuota, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapDeadLetterQuotaAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DeadLetterQuota, value: float) -> float:
        return min(value, self.cap)


@dataclass
class DeadLetterQuotaEngine:
    """Runs the dead letter quota steps in order and keeps a trace of each."""

    steps: list[DeadLetterQuotaAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DeadLetterQuota) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DeadLetterQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_dead_letter_quota_engine() -> DeadLetterQuotaEngine:
    return DeadLetterQuotaEngine(
        steps=[RoundingDeadLetterQuotaAdjuster(step=0.5), MinimumDeadLetterQuotaAdjuster(minimum=26.0), PercentDeadLetterQuotaAdjuster(percent=-17.9), CountryDeadLetterQuotaAdjuster(factors={"west": 1.39}), CapDeadLetterQuotaAdjuster(cap=4150.0)],
        trace=[],
        floor=0.4,
        ceiling=42562.3,
    )


@dataclass
class DeadLetterQuotaService:
    """Moves dead letter quotas through their life cycle and keeps a journal of what it did."""

    store: DeadLetterQuotaStore
    validator: DeadLetterQuotaValidator
    clock: Clock
    journal: list[str]
    engine: DeadLetterQuotaEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(DeadLetterQuotaStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DeadLetterQuotaStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter quota {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_dead_letter_quota_service(store: DeadLetterQuotaStore, clock: Clock) -> DeadLetterQuotaService:
    return DeadLetterQuotaService(
        store=store,
        validator=default_dead_letter_quota_validator(),
        clock=clock,
        journal=[],
        engine=default_dead_letter_quota_engine(),
    )


def normalize_dead_letter_quota_code(code: str) -> str:
    """Puts a dead letter quota code in its canonical DLQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DLQ-"):
        return clean
    return f"DLQ-{clean.replace(' ', '-')}"


def dead_letter_quota_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.91
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def dead_letter_quota_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_weighted_schema_assignments_for_quota(items: list[WeightedSchemaAssignment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_dead_letter_quotas_from_assignment(items: list[WeightedSchemaAssignment]) -> list[DeadLetterQuota]:
    out: list[DeadLetterQuota] = []
    for item in items:
        derived = new_dead_letter_quota(item.code + "-plan", item.label())
        out.append(derived)
    return out


def plan_dead_letter_quota(item: DeadLetterQuota) -> str:
    return normalize_weighted_schema_assignment_code(item.code)
