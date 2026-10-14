"""Legacy purpose audits: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class LegacyPurposeAuditStatus(StrEnum):
    """Where a legacy purpose audit is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LegacyPurposeAudit:
    """The record of a legacy purpose audit and its current status."""

    code: str
    name: str
    bytes_scanned: int
    revision: int
    timezone: str
    checksum: str
    freshness_hours: int
    capacity: int
    status: LegacyPurposeAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyPurposeAuditStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LegacyPurposeAuditStatus) -> bool:
        match self.status:
            case LegacyPurposeAuditStatus.DRAFT:
                return next_ == LegacyPurposeAuditStatus.PENDING
            case LegacyPurposeAuditStatus.PENDING:
                return next_ == LegacyPurposeAuditStatus.ACTIVE
            case LegacyPurposeAuditStatus.ACTIVE:
                return next_ == LegacyPurposeAuditStatus.CLOSED
            case LegacyPurposeAuditStatus.SUSPENDED:
                return next_ == LegacyPurposeAuditStatus.CLOSED
        return False

    def move_to(self, next_: LegacyPurposeAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy purpose audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_exposure(self) -> float:
        return round(float(self.revision) * float(self.freshness_hours), 2)

    def copy(self) -> LegacyPurposeAudit:
        return LegacyPurposeAudit(
            code=self.code,
            name=self.name,
            bytes_scanned=self.bytes_scanned,
            revision=self.revision,
            timezone=self.timezone,
            checksum=self.checksum,
            freshness_hours=self.freshness_hours,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_legacy_purpose_audit(code: str, name: str) -> LegacyPurposeAudit:
    """Starts a legacy purpose audit in status draft."""
    return LegacyPurposeAudit(
        code=code,
        name=name,
        bytes_scanned=0,
        revision=0,
        timezone="",
        checksum="",
        freshness_hours=0,
        capacity=0,
        status=LegacyPurposeAuditStatus.DRAFT,
    )


class LegacyPurposeAuditRule(Protocol):
    """A rule a legacy purpose audit must pass. Check returns its problems, or none."""

    def check(self, item: LegacyPurposeAudit) -> list[str]: ...


@dataclass
class LegacyPurposeAuditCapacityRangeRule:
    min: int
    max: int

    def check(self, item: LegacyPurposeAudit) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class LegacyPurposeAuditRequiredTimezoneRule:
    message: str

    def check(self, item: LegacyPurposeAudit) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyPurposeAuditTimezoneLengthRule:
    max_length: int

    def check(self, item: LegacyPurposeAudit) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyPurposeAuditChecksumLengthRule:
    max_length: int

    def check(self, item: LegacyPurposeAudit) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyPurposeAuditBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: LegacyPurposeAudit) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class LegacyPurposeAuditCodeLengthRule:
    max_length: int

    def check(self, item: LegacyPurposeAudit) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyPurposeAuditValidator:
    """Runs every rule of a legacy purpose audit."""

    rules: list[LegacyPurposeAuditRule]

    def validate(self, item: LegacyPurposeAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyPurposeAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyPurposeAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_purpose_audit_validator() -> LegacyPurposeAuditValidator:
    return LegacyPurposeAuditValidator(
        rules=[LegacyPurposeAuditCapacityRangeRule(min=16, max=64), LegacyPurposeAuditRequiredTimezoneRule(message="legacy purpose audit needs this field"), LegacyPurposeAuditTimezoneLengthRule(max_length=255), LegacyPurposeAuditChecksumLengthRule(max_length=16), LegacyPurposeAuditBytesScannedRangeRule(min=80, max=120), LegacyPurposeAuditCodeLengthRule(max_length=3600)],
    )


class LegacyPurposeAuditStore(Protocol):
    """Keeps legacy purpose audits by code."""

    def find(self, code: str) -> LegacyPurposeAudit | None: ...

    def save(self, item: LegacyPurposeAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyPurposeAudit]: ...


@dataclass
class MemoryLegacyPurposeAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyPurposeAudit]
    order: list[str]

    def find(self, code: str) -> LegacyPurposeAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyPurposeAudit) -> None:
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

    def list(self) -> list[LegacyPurposeAudit]:
        out: list[LegacyPurposeAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_purpose_audit_store() -> LegacyPurposeAuditStore:
    return MemoryLegacyPurposeAuditStore(items={}, order=[])


@dataclass
class CachedLegacyPurposeAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyPurposeAuditStore
    entries: dict[str, LegacyPurposeAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyPurposeAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyPurposeAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyPurposeAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyPurposeAudit]:
        return self.inner.list()


def new_cached_legacy_purpose_audit_store(
    inner: MemoryLegacyPurposeAuditStore,
    ttl: int,
    clock: Clock,
) -> LegacyPurposeAuditStore:
    return CachedLegacyPurposeAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyPurposeAuditQuery:
    """Selects legacy purpose audits. Empty fields match all."""

    name: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyPurposeAudit) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyPurposeAudit]) -> list[LegacyPurposeAudit]:
        matched: list[LegacyPurposeAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_purpose_audits(
    store: LegacyPurposeAuditStore,
    query: LegacyPurposeAuditQuery,
) -> list[LegacyPurposeAudit]:
    return query.apply(store.list())


class LegacyPurposeAuditStep(Protocol):
    """One step of the legacy purpose audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyPurposeAudit, value: float) -> float: ...


@dataclass
class CapLegacyPurposeAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyPurposeAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LegacyPurposeAuditCapacityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus capacity times {self.weight}"

    def adjust(self, item: LegacyPurposeAudit, value: float) -> float:
        return value + float(item.capacity) * self.weight


@dataclass
class MinimumLegacyPurposeAuditAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyPurposeAudit, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingLegacyPurposeAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyPurposeAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedLegacyPurposeAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyPurposeAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LegacyPurposeAuditEngine:
    """Runs the legacy purpose audit steps in order and keeps a trace of each."""

    steps: list[LegacyPurposeAuditStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LegacyPurposeAudit) -> float:
        current = item.net_exposure()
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

    def evaluate_all(self, items: list[LegacyPurposeAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_legacy_purpose_audit_engine(flags: Registry) -> LegacyPurposeAuditEngine:
    return LegacyPurposeAuditEngine(
        steps=[CapLegacyPurposeAuditAdjuster(cap=40217.0), LegacyPurposeAuditCapacityOffsetAdjuster(weight=1.93), MinimumLegacyPurposeAuditAdjuster(minimum=29.6), RoundingLegacyPurposeAuditAdjuster(step=1.0), FlaggedLegacyPurposeAuditAdjuster(flags=flags, flag="legacy-purpose-audit-tiered", percent=1.6)],
        trace=[],
        floor=4.8,
        ceiling=77148.9,
    )


def legacy_purpose_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def normalize_legacy_purpose_audit_code(code: str) -> str:
    """Puts a legacy purpose audit code in its canonical LPA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LPA-"):
        return clean
    return f"LPA-{clean.replace(' ', '-')}"
