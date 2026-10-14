"""Adaptive audit manifests: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AdaptiveAuditManifestStatus(StrEnum):
    """Where a adaptive audit manifest is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class AdaptiveAuditManifest:
    """A adaptive audit manifest as the audit team keeps it."""

    code: str
    label: str
    updated_at: int
    minimum: float
    watermark: int
    margin: float
    null_ratio: float
    status: AdaptiveAuditManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveAuditManifestStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveAuditManifestStatus) -> bool:
        match self.status:
            case AdaptiveAuditManifestStatus.DRAFT:
                match next_:
                    case AdaptiveAuditManifestStatus.CLOSED:
                        return True
                return False
            case AdaptiveAuditManifestStatus.PENDING:
                return next_ == AdaptiveAuditManifestStatus.ACTIVE
            case AdaptiveAuditManifestStatus.ACTIVE:
                match next_:
                    case AdaptiveAuditManifestStatus.CLOSED:
                        return True
                return False
            case AdaptiveAuditManifestStatus.SUSPENDED:
                return next_ == AdaptiveAuditManifestStatus.CLOSED
        return False

    def move_to(self, next_: AdaptiveAuditManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive audit manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{'adaptive audit manifest'} {self.code}"

    def weighted_load(self) -> float:
        return round(self.margin + float(self.watermark), 2)

    def copy(self) -> AdaptiveAuditManifest:
        return AdaptiveAuditManifest(
            code=self.code,
            label=self.label,
            updated_at=self.updated_at,
            minimum=self.minimum,
            watermark=self.watermark,
            margin=self.margin,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_adaptive_audit_manifest(code: str, label: str) -> AdaptiveAuditManifest:
    """Starts a adaptive audit manifest in status draft."""
    return AdaptiveAuditManifest(
        code=code,
        label=label,
        updated_at=0,
        minimum=0.0,
        watermark=0,
        margin=0.0,
        null_ratio=0.0,
        status=AdaptiveAuditManifestStatus.DRAFT,
    )


class AdaptiveAuditManifestRule(Protocol):
    """A rule a adaptive audit manifest must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveAuditManifest) -> list[str]: ...


@dataclass
class AdaptiveAuditManifestCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveAuditManifest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveAuditManifestMinimumRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveAuditManifest) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveAuditManifestLabelLengthRule:
    max_length: int

    def check(self, item: AdaptiveAuditManifest) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveAuditManifestCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveAuditManifest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveAuditManifestValidator:
    """Runs every rule of a adaptive audit manifest."""

    rules: list[AdaptiveAuditManifestRule]

    def validate(self, item: AdaptiveAuditManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveAuditManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveAuditManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_audit_manifest_validator() -> AdaptiveAuditManifestValidator:
    return AdaptiveAuditManifestValidator(
        rules=[AdaptiveAuditManifestCodePrefixRule(prefix="X"), AdaptiveAuditManifestMinimumRangeRule(min=7.8, max=2359.0), AdaptiveAuditManifestLabelLengthRule(max_length=80), AdaptiveAuditManifestCodeLengthRule(max_length=255)],
    )


class AdaptiveAuditManifestStore(Protocol):
    """Keeps adaptive audit manifests by code."""

    def find(self, code: str) -> AdaptiveAuditManifest | None: ...

    def save(self, item: AdaptiveAuditManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveAuditManifest]: ...


@dataclass
class MemoryAdaptiveAuditManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveAuditManifest]
    order: list[str]

    def find(self, code: str) -> AdaptiveAuditManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveAuditManifest) -> None:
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

    def list(self) -> list[AdaptiveAuditManifest]:
        out: list[AdaptiveAuditManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_audit_manifest_store() -> AdaptiveAuditManifestStore:
    return MemoryAdaptiveAuditManifestStore(items={}, order=[])


@dataclass
class CachedAdaptiveAuditManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveAuditManifestStore
    entries: dict[str, AdaptiveAuditManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveAuditManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveAuditManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveAuditManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveAuditManifest]:
        return self.inner.list()


def new_cached_adaptive_audit_manifest_store(
    inner: MemoryAdaptiveAuditManifestStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveAuditManifestStore:
    return CachedAdaptiveAuditManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveAuditManifestQuery:
    """Selects adaptive audit manifests. Empty fields match all."""

    label: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveAuditManifest) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveAuditManifest]) -> list[AdaptiveAuditManifest]:
        matched: list[AdaptiveAuditManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_audit_manifests(
    store: AdaptiveAuditManifestStore,
    query: AdaptiveAuditManifestQuery,
) -> list[AdaptiveAuditManifest]:
    return query.apply(store.list())


class AdaptiveAuditManifestAdjuster(Protocol):
    """One step of the adaptive audit manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveAuditManifest, value: float) -> float: ...


@dataclass
class RoundingAdaptiveAuditManifestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveAuditManifest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedAdaptiveAuditManifestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveAuditManifest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumAdaptiveAuditManifestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveAuditManifest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentAdaptiveAuditManifestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveAuditManifest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapAdaptiveAuditManifestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveAuditManifest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LabelAdaptiveAuditManifestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: AdaptiveAuditManifest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class AdaptiveAuditManifestEngine:
    """Runs the adaptive audit manifest steps in order and keeps a trace of each."""

    steps: list[AdaptiveAuditManifestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AdaptiveAuditManifest) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveAuditManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_adaptive_audit_manifest_engine(flags: Registry) -> AdaptiveAuditManifestEngine:
    return AdaptiveAuditManifestEngine(
        steps=[RoundingAdaptiveAuditManifestAdjuster(step=0.5), FlaggedAdaptiveAuditManifestAdjuster(flags=flags, flag="adaptive-audit-manifest-batched", percent=2.9), MinimumAdaptiveAuditManifestAdjuster(minimum=29.0), PercentAdaptiveAuditManifestAdjuster(percent=15.3), CapAdaptiveAuditManifestAdjuster(cap=22836.0), LabelAdaptiveAuditManifestAdjuster(factors={"east": 1.13})],
        trace=[],
        floor=4.4,
        ceiling=33177.6,
    )


@dataclass
class AdaptiveAuditManifestReport:
    """Totals of adaptive audit manifests by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_adaptive_audit_manifest_report(
    title: str,
    items: list[AdaptiveAuditManifest],
    clock: Clock,
) -> AdaptiveAuditManifestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return AdaptiveAuditManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AdaptiveAuditManifestService:
    """Moves adaptive audit manifests through their life cycle and keeps a journal of what it did."""

    store: AdaptiveAuditManifestStore
    validator: AdaptiveAuditManifestValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveAuditManifestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive audit manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveAuditManifestStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive audit manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveAuditManifestStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive audit manifest {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_adaptive_audit_manifest_service(
    store: AdaptiveAuditManifestStore,
    clock: Clock,
    flags: Registry,
) -> AdaptiveAuditManifestService:
    return AdaptiveAuditManifestService(
        store=store,
        validator=default_adaptive_audit_manifest_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_audit_manifest_engine(flags),
    )


def classify_adaptive_audit_manifest(score: float) -> str:
    """Names the band a adaptive audit manifest score falls in."""
    if score < 16.6:
        return "medium"
    if score < 38.6:
        return "minimal"
    if score < 69.7:
        return "watch"
    return "low"


def probe_adaptive_audit_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-audit-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def adaptive_audit_manifest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.29
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def adaptive_audit_manifest_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
