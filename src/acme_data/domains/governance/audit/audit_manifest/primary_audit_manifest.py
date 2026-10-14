"""Primary audit manifests: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class PrimaryAuditManifestStatus(StrEnum):
    """Where a primary audit manifest is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PrimaryAuditManifest:
    """One primary audit manifest, with what the planners need to act on it."""

    code: str
    label: str
    freshness_hours: int
    approved: bool
    drift: float
    expires_at: int
    pinned: bool
    margin: float
    status: PrimaryAuditManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryAuditManifestStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PrimaryAuditManifestStatus) -> bool:
        match self.status:
            case PrimaryAuditManifestStatus.CREATED:
                match next_:
                    case PrimaryAuditManifestStatus.PUBLISHED:
                        return True
                return False
            case PrimaryAuditManifestStatus.VALIDATED:
                match next_:
                    case PrimaryAuditManifestStatus.PUBLISHED:
                        return True
                return False
            case PrimaryAuditManifestStatus.PUBLISHED:
                return next_ == PrimaryAuditManifestStatus.RETIRED
        return False

    def move_to(self, next_: PrimaryAuditManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary audit manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_exposure(self) -> float:
        return round(self.margin * self.drift, 2)

    def copy(self) -> PrimaryAuditManifest:
        return PrimaryAuditManifest(
            code=self.code,
            label=self.label,
            freshness_hours=self.freshness_hours,
            approved=self.approved,
            drift=self.drift,
            expires_at=self.expires_at,
            pinned=self.pinned,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_primary_audit_manifest(code: str, label: str) -> PrimaryAuditManifest:
    """Starts a primary audit manifest in status created."""
    return PrimaryAuditManifest(
        code=code,
        label=label,
        freshness_hours=0,
        approved=False,
        drift=0.0,
        expires_at=0,
        pinned=False,
        margin=0.0,
        status=PrimaryAuditManifestStatus.CREATED,
    )


class PrimaryAuditManifestRule(Protocol):
    """A rule a primary audit manifest must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryAuditManifest) -> list[str]: ...


@dataclass
class PrimaryAuditManifestAllowedCodeRule:
    allowed: list[str]

    def check(self, item: PrimaryAuditManifest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is inconsistent"]
        return []


@dataclass
class PrimaryAuditManifestExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryAuditManifest) -> list[str]:
        value = item.expires_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"expires at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"expires at {value} is above {self.max}")
        return problems


@dataclass
class PrimaryAuditManifestCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryAuditManifest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryAuditManifestDriftRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryAuditManifest) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryAuditManifestValidator:
    """Runs every rule of a primary audit manifest."""

    rules: list[PrimaryAuditManifestRule]

    def validate(self, item: PrimaryAuditManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryAuditManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryAuditManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_audit_manifest_validator() -> PrimaryAuditManifestValidator:
    return PrimaryAuditManifestValidator(
        rules=[PrimaryAuditManifestAllowedCodeRule(allowed=["legacy", "fallback"]), PrimaryAuditManifestExpiresAtRangeRule(min=255, max=1000), PrimaryAuditManifestCodePrefixRule(prefix="OPS"), PrimaryAuditManifestDriftRangeRule(min=2.2, max=925.1)],
    )


class PrimaryAuditManifestStore(Protocol):
    """Keeps primary audit manifests by code."""

    def find(self, code: str) -> PrimaryAuditManifest | None: ...

    def save(self, item: PrimaryAuditManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryAuditManifest]: ...


@dataclass
class MemoryPrimaryAuditManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryAuditManifest]
    order: list[str]

    def find(self, code: str) -> PrimaryAuditManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryAuditManifest) -> None:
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

    def list(self) -> list[PrimaryAuditManifest]:
        out: list[PrimaryAuditManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_audit_manifest_store() -> PrimaryAuditManifestStore:
    return MemoryPrimaryAuditManifestStore(items={}, order=[])


@dataclass
class CachedPrimaryAuditManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryAuditManifestStore
    entries: dict[str, PrimaryAuditManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryAuditManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryAuditManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryAuditManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryAuditManifest]:
        return self.inner.list()


def new_cached_primary_audit_manifest_store(
    inner: MemoryPrimaryAuditManifestStore,
    ttl: int,
    clock: Clock,
) -> PrimaryAuditManifestStore:
    return CachedPrimaryAuditManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryAuditManifestQuery:
    """Selects primary audit manifests. Empty fields match all."""

    label: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryAuditManifest) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryAuditManifest]) -> list[PrimaryAuditManifest]:
        matched: list[PrimaryAuditManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_audit_manifests(
    store: PrimaryAuditManifestStore,
    query: PrimaryAuditManifestQuery,
) -> list[PrimaryAuditManifest]:
    return query.apply(store.list())


class PrimaryAuditManifestModifier(Protocol):
    """One step of the primary audit manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryAuditManifest, value: float) -> float: ...


@dataclass
class MinimumPrimaryAuditManifestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryAuditManifest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LabelPrimaryAuditManifestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: PrimaryAuditManifest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapPrimaryAuditManifestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryAuditManifest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredPrimaryAuditManifestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryAuditManifest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PrimaryAuditManifestDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: PrimaryAuditManifest, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class PrimaryAuditManifestEngine:
    """Runs the primary audit manifest steps in order and keeps a trace of each."""

    steps: list[PrimaryAuditManifestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PrimaryAuditManifest) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryAuditManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_primary_audit_manifest_engine() -> PrimaryAuditManifestEngine:
    return PrimaryAuditManifestEngine(
        steps=[MinimumPrimaryAuditManifestAdjuster(minimum=13.6), LabelPrimaryAuditManifestAdjuster(factors={"central": 0.89, "south": 1.1, "retail": 0.83}), CapPrimaryAuditManifestAdjuster(cap=36562.0), TieredPrimaryAuditManifestAdjuster(bounds=[3798.0, 3962.0, 5990.0, 9374.0], rates=[1.02, 0.96, 1.17, 0.85]), PrimaryAuditManifestDriftOffsetAdjuster(weight=0.74)],
        trace=[],
        floor=0.3,
        ceiling=89876.7,
    )


@dataclass
class PrimaryAuditManifestManager:
    """Moves primary audit manifests through their life cycle and keeps a journal of what it did."""

    store: PrimaryAuditManifestStore
    validator: PrimaryAuditManifestValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryAuditManifestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary audit manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryAuditManifestStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary audit manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryAuditManifestStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary audit manifest {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_primary_audit_manifest_manager(
    store: PrimaryAuditManifestStore,
    clock: Clock,
) -> PrimaryAuditManifestManager:
    return PrimaryAuditManifestManager(
        store=store,
        validator=default_primary_audit_manifest_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_audit_manifest_engine(),
    )


def primary_audit_manifest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.44
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_primary_audit_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-audit-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
