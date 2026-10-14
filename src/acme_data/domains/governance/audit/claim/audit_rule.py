"""Audit rules: the record, its stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class AuditRuleStatus(StrEnum):
    """Where a audit rule is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class AuditRule:
    """A audit rule as the audit team keeps it."""

    code: str
    title: str
    phone: str
    checksum: str
    model_id: str
    grace_days: int
    schema_version: int
    limit: int
    duration_minutes: int
    quantity: int
    job_id: str
    status: AuditRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AuditRuleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: AuditRuleStatus) -> bool:
        match self.status:
            case AuditRuleStatus.REQUESTED:
                match next_:
                    case AuditRuleStatus.GRANTED | AuditRuleStatus.EXPIRED:
                        return True
                return False
            case AuditRuleStatus.GRANTED:
                match next_:
                    case AuditRuleStatus.REVOKED | AuditRuleStatus.EXPIRED:
                        return True
                return False
            case AuditRuleStatus.REVOKED:
                match next_:
                    case AuditRuleStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: AuditRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"audit rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'audit rule'} {self.code}"

    def projected_exposure(self) -> float:
        return round(float(self.limit) + float(self.quantity), 2)

    def copy(self) -> AuditRule:
        return AuditRule(
            code=self.code,
            title=self.title,
            phone=self.phone,
            checksum=self.checksum,
            model_id=self.model_id,
            grace_days=self.grace_days,
            schema_version=self.schema_version,
            limit=self.limit,
            duration_minutes=self.duration_minutes,
            quantity=self.quantity,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_audit_rule(code: str, title: str) -> AuditRule:
    """Starts a audit rule in status requested."""
    return AuditRule(
        code=code,
        title=title,
        phone="",
        checksum="",
        model_id="",
        grace_days=0,
        schema_version=0,
        limit=0,
        duration_minutes=0,
        quantity=0,
        job_id="",
        status=AuditRuleStatus.REQUESTED,
    )


class AuditRuleStore(Protocol):
    """Keeps audit rules by code."""

    def find(self, code: str) -> AuditRule | None: ...

    def save(self, item: AuditRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AuditRule]: ...


@dataclass
class MemoryAuditRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AuditRule]
    order: list[str]

    def find(self, code: str) -> AuditRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AuditRule) -> None:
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

    def list(self) -> list[AuditRule]:
        out: list[AuditRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_audit_rule_store() -> AuditRuleStore:
    return MemoryAuditRuleStore(items={}, order=[])


@dataclass
class CachedAuditRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAuditRuleStore
    entries: dict[str, AuditRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AuditRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AuditRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AuditRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AuditRule]:
        return self.inner.list()


def new_cached_audit_rule_store(inner: MemoryAuditRuleStore, ttl: int, clock: Clock) -> AuditRuleStore:
    return CachedAuditRuleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AuditRuleQuery:
    """Selects audit rules. Empty fields match all."""

    title: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: AuditRule) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AuditRule]) -> list[AuditRule]:
        matched: list[AuditRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_audit_rules(store: AuditRuleStore, query: AuditRuleQuery) -> list[AuditRule]:
    return query.apply(store.list())


class AuditRuleStep(Protocol):
    """One step of the audit rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AuditRule, value: float) -> float: ...


@dataclass
class TitleAuditRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: AuditRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedAuditRuleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AuditRule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredAuditRuleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AuditRule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumAuditRuleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AuditRule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class AuditRuleEngine:
    """Runs the audit rule steps in order and keeps a trace of each."""

    steps: list[AuditRuleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AuditRule) -> float:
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

    def evaluate_all(self, items: list[AuditRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_audit_rule_engine(flags: Registry) -> AuditRuleEngine:
    return AuditRuleEngine(
        steps=[TitleAuditRuleAdjuster(factors={"central": 0.81, "west": 0.71}), FlaggedAuditRuleAdjuster(flags=flags, flag="audit-rule-scheduled", percent=-4.9), TieredAuditRuleAdjuster(bounds=[778.0, 793.0, 5966.0, 6723.0], rates=[1.15, 1.15, 1.15, 0.96]), MinimumAuditRuleAdjuster(minimum=34.9)],
        trace=[],
        floor=4.6,
        ceiling=58764.4,
    )


def normalize_audit_rule_code(code: str) -> str:
    """Puts a audit rule code in its canonical AR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AR-"):
        return clean
    return f"AR-{clean.replace(' ', '-')}"


def probe_audit_rule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("audit-rule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_audit_rule(score: float) -> str:
    """Names the band a audit rule score falls in."""
    if score < 13.9:
        return "critical"
    if score < 55.2:
        return "elevated"
    if score < 97.9:
        return "watch"
    return "ok"
