"""Audit quotas: the record, its validation rules, stores, calculation, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.purpose.primary_purpose_forecast.default_purpose_policy import (
    DefaultPurposePolicy,
)
from acme_data.domains.governance.purpose.primary_purpose_forecast.weighted_purpose_adjustment import (
    normalize_weighted_purpose_adjustment_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AuditQuotaStatus(StrEnum):
    """Where a audit quota is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class AuditQuota:
    """The record of a audit quota and its current status."""

    code: str
    label: str
    sequence: int
    notes: str
    schema_version: int
    tags: list[str]
    status: AuditQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AuditQuotaStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: AuditQuotaStatus) -> bool:
        match self.status:
            case AuditQuotaStatus.IDLE:
                match next_:
                    case AuditQuotaStatus.DRAINING:
                        return True
                return False
            case AuditQuotaStatus.WARMING:
                return next_ == AuditQuotaStatus.READY
            case AuditQuotaStatus.READY:
                return next_ == AuditQuotaStatus.DRAINING or next_ == AuditQuotaStatus.STOPPED
            case AuditQuotaStatus.DRAINING:
                return next_ == AuditQuotaStatus.STOPPED
        return False

    def move_to(self, next_: AuditQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"audit quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_total(self) -> float:
        return round(float(self.schema_version) - float(self.sequence), 2)

    def copy(self) -> AuditQuota:
        return AuditQuota(
            code=self.code,
            label=self.label,
            sequence=self.sequence,
            notes=self.notes,
            schema_version=self.schema_version,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_audit_quota(code: str, label: str) -> AuditQuota:
    """Starts a audit quota in status idle."""
    return AuditQuota(
        code=code,
        label=label,
        sequence=0,
        notes="",
        schema_version=0,
        tags=[],
        status=AuditQuotaStatus.IDLE,
    )


class AuditQuotaRule(Protocol):
    """A rule a audit quota must pass. Check returns its problems, or none."""

    def check(self, item: AuditQuota) -> list[str]: ...


@dataclass
class AuditQuotaCodePrefixRule:
    prefix: str

    def check(self, item: AuditQuota) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AuditQuotaNotesLengthRule:
    max_length: int

    def check(self, item: AuditQuota) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AuditQuotaLabelLengthRule:
    max_length: int

    def check(self, item: AuditQuota) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AuditQuotaSequenceRangeRule:
    min: int
    max: int

    def check(self, item: AuditQuota) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class AuditQuotaRequiredCodeRule:
    message: str

    def check(self, item: AuditQuota) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AuditQuotaSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: AuditQuota) -> list[str]:
        value = item.schema_version
        if value < self.min or value > self.max:
            return [f"schema version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AuditQuotaValidator:
    """Runs every rule of a audit quota."""

    rules: list[AuditQuotaRule]

    def validate(self, item: AuditQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AuditQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AuditQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_audit_quota_validator() -> AuditQuotaValidator:
    return AuditQuotaValidator(
        rules=[AuditQuotaCodePrefixRule(prefix="X"), AuditQuotaNotesLengthRule(max_length=120), AuditQuotaLabelLengthRule(max_length=120), AuditQuotaSequenceRangeRule(min=64, max=1000), AuditQuotaRequiredCodeRule(message="audit quota needs an entry"), AuditQuotaSchemaVersionRangeRule(min=80, max=3600)],
    )


class AuditQuotaStore(Protocol):
    """Keeps audit quotas by code."""

    def find(self, code: str) -> AuditQuota | None: ...

    def save(self, item: AuditQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AuditQuota]: ...


@dataclass
class MemoryAuditQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AuditQuota]
    order: list[str]

    def find(self, code: str) -> AuditQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AuditQuota) -> None:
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

    def list(self) -> list[AuditQuota]:
        out: list[AuditQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_audit_quota_store() -> AuditQuotaStore:
    return MemoryAuditQuotaStore(items={}, order=[])


@dataclass
class CachedAuditQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAuditQuotaStore
    entries: dict[str, AuditQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AuditQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AuditQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AuditQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AuditQuota]:
        return self.inner.list()


def new_cached_audit_quota_store(inner: MemoryAuditQuotaStore, ttl: int, clock: Clock) -> AuditQuotaStore:
    return CachedAuditQuotaStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AuditQuotaQuery:
    """Selects audit quotas. Empty fields match all."""

    label: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: AuditQuota) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AuditQuota]) -> list[AuditQuota]:
        matched: list[AuditQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_audit_quotas(store: AuditQuotaStore, query: AuditQuotaQuery) -> list[AuditQuota]:
    return query.apply(store.list())


class AuditQuotaModifier(Protocol):
    """One step of the audit quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AuditQuota, value: float) -> float: ...


@dataclass
class FlaggedAuditQuotaAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AuditQuota, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelAuditQuotaAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: AuditQuota, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumAuditQuotaAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AuditQuota, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentAuditQuotaAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AuditQuota, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredAuditQuotaAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AuditQuota, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class AuditQuotaSchemaVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus schema version times {self.weight}"

    def adjust(self, item: AuditQuota, value: float) -> float:
        return value + float(item.schema_version) * self.weight


@dataclass
class AuditQuotaEngine:
    """Runs the audit quota steps in order and keeps a trace of each."""

    steps: list[AuditQuotaModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AuditQuota) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AuditQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_audit_quota_engine(flags: Registry) -> AuditQuotaEngine:
    return AuditQuotaEngine(
        steps=[FlaggedAuditQuotaAdjuster(flags=flags, flag="audit-quota-capped", percent=-8.0), LabelAuditQuotaAdjuster(factors={"retail": 0.98, "north": 1.21}), MinimumAuditQuotaAdjuster(minimum=0.2), PercentAuditQuotaAdjuster(percent=16.1), TieredAuditQuotaAdjuster(bounds=[425.0, 2318.0, 5747.0, 7320.0], rates=[0.85, 0.86, 0.98, 0.82]), AuditQuotaSchemaVersionOffsetAdjuster(weight=0.6)],
        trace=[],
        floor=4.7,
        ceiling=58340.4,
    )


@dataclass
class AuditQuotaReport:
    """Totals of audit quotas by label."""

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


def build_audit_quota_report(title: str, items: list[AuditQuota], clock: Clock) -> AuditQuotaReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return AuditQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AuditQuotaCoordinator:
    """Moves audit quotas through their life cycle and keeps a journal of what it did."""

    store: AuditQuotaStore
    validator: AuditQuotaValidator
    clock: Clock
    journal: list[str]
    engine: AuditQuotaEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"audit quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(AuditQuotaStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"audit quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AuditQuotaStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"audit quota {code} not found")
        result = self.engine.compute(item)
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


def new_audit_quota_coordinator(store: AuditQuotaStore, clock: Clock, flags: Registry) -> AuditQuotaCoordinator:
    return AuditQuotaCoordinator(
        store=store,
        validator=default_audit_quota_validator(),
        clock=clock,
        journal=[],
        engine=default_audit_quota_engine(flags),
    )


def audit_quota_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.4
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_audit_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("audit-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_default_purpose_policies_for_quota(items: list[DefaultPurposePolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_audit_quotas_from_policy(items: list[DefaultPurposePolicy]) -> list[AuditQuota]:
    out: list[AuditQuota] = []
    for item in items:
        derived = new_audit_quota(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def match_audit_quota(item: AuditQuota) -> str:
    return normalize_weighted_purpose_adjustment_code(item.code)
