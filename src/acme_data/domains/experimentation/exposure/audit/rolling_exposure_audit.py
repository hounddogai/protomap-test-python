"""Rolling exposure audits: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RollingExposureAuditStatus(StrEnum):
    """Where a rolling exposure audit is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RollingExposureAudit:
    """The record of a rolling exposure audit and its current status."""

    code: str
    label: str
    sample_rate: float
    summary: str
    external_ref: str
    phone: str
    quantity: int
    accuracy: float
    status: RollingExposureAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingExposureAuditStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RollingExposureAuditStatus) -> bool:
        match self.status:
            case RollingExposureAuditStatus.REQUESTED:
                return next_ == RollingExposureAuditStatus.GRANTED or next_ == RollingExposureAuditStatus.REVOKED
            case RollingExposureAuditStatus.GRANTED:
                match next_:
                    case RollingExposureAuditStatus.REVOKED:
                        return True
                return False
            case RollingExposureAuditStatus.REVOKED:
                return next_ == RollingExposureAuditStatus.EXPIRED
        return False

    def move_to(self, next_: RollingExposureAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling exposure audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_exposure(self) -> float:
        return round(self.accuracy * self.sample_rate, 2)

    def copy(self) -> RollingExposureAudit:
        return RollingExposureAudit(
            code=self.code,
            label=self.label,
            sample_rate=self.sample_rate,
            summary=self.summary,
            external_ref=self.external_ref,
            phone=self.phone,
            quantity=self.quantity,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_rolling_exposure_audit(code: str, label: str) -> RollingExposureAudit:
    """Starts a rolling exposure audit in status requested."""
    return RollingExposureAudit(
        code=code,
        label=label,
        sample_rate=0.0,
        summary="",
        external_ref="",
        phone="",
        quantity=0,
        accuracy=0.0,
        status=RollingExposureAuditStatus.REQUESTED,
    )


class RollingExposureAuditRule(Protocol):
    """A rule a rolling exposure audit must pass. Check returns its problems, or none."""

    def check(self, item: RollingExposureAudit) -> list[str]: ...


@dataclass
class RollingExposureAuditLabelLengthRule:
    max_length: int

    def check(self, item: RollingExposureAudit) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingExposureAuditAllowedSummaryRule:
    allowed: list[str]

    def check(self, item: RollingExposureAudit) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.summary) in self.allowed:
            return [f"summary {item.summary} is out of range"]
        return []


@dataclass
class RollingExposureAuditRequiredCodeRule:
    message: str

    def check(self, item: RollingExposureAudit) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingExposureAuditRequiredExternalRefRule:
    message: str

    def check(self, item: RollingExposureAudit) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingExposureAuditCodePrefixRule:
    prefix: str

    def check(self, item: RollingExposureAudit) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingExposureAuditRequiredSummaryRule:
    message: str

    def check(self, item: RollingExposureAudit) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingExposureAuditValidator:
    """Runs every rule of a rolling exposure audit."""

    rules: list[RollingExposureAuditRule]

    def validate(self, item: RollingExposureAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingExposureAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingExposureAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_exposure_audit_validator() -> RollingExposureAuditValidator:
    return RollingExposureAuditValidator(
        rules=[RollingExposureAuditLabelLengthRule(max_length=3600), RollingExposureAuditAllowedSummaryRule(allowed=["adaptive", "default"]), RollingExposureAuditRequiredCodeRule(message="rolling exposure audit needs an entry"), RollingExposureAuditRequiredExternalRefRule(message="rolling exposure audit needs this field"), RollingExposureAuditCodePrefixRule(prefix="X"), RollingExposureAuditRequiredSummaryRule(message="rolling exposure audit needs an entry")],
    )


class RollingExposureAuditStore(Protocol):
    """Keeps rolling exposure audits by code."""

    def find(self, code: str) -> RollingExposureAudit | None: ...

    def save(self, item: RollingExposureAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingExposureAudit]: ...


@dataclass
class MemoryRollingExposureAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingExposureAudit]
    order: list[str]

    def find(self, code: str) -> RollingExposureAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingExposureAudit) -> None:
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

    def list(self) -> list[RollingExposureAudit]:
        out: list[RollingExposureAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_exposure_audit_store() -> RollingExposureAuditStore:
    return MemoryRollingExposureAuditStore(items={}, order=[])


@dataclass
class CachedRollingExposureAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingExposureAuditStore
    entries: dict[str, RollingExposureAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingExposureAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingExposureAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingExposureAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingExposureAudit]:
        return self.inner.list()


def new_cached_rolling_exposure_audit_store(
    inner: MemoryRollingExposureAuditStore,
    ttl: int,
    clock: Clock,
) -> RollingExposureAuditStore:
    return CachedRollingExposureAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingExposureAuditQuery:
    """Selects rolling exposure audits. Empty fields match all."""

    label: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingExposureAudit) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingExposureAudit]) -> list[RollingExposureAudit]:
        matched: list[RollingExposureAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_exposure_audits(
    store: RollingExposureAuditStore,
    query: RollingExposureAuditQuery,
) -> list[RollingExposureAudit]:
    return query.apply(store.list())


class RollingExposureAuditStep(Protocol):
    """One step of the rolling exposure audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingExposureAudit, value: float) -> float: ...


@dataclass
class FlaggedRollingExposureAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingExposureAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentRollingExposureAuditAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingExposureAudit, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredRollingExposureAuditAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingExposureAudit, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumRollingExposureAuditAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingExposureAudit, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RollingExposureAuditEngine:
    """Runs the rolling exposure audit steps in order and keeps a trace of each."""

    steps: list[RollingExposureAuditStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RollingExposureAudit) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[RollingExposureAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_rolling_exposure_audit_engine(flags: Registry) -> RollingExposureAuditEngine:
    return RollingExposureAuditEngine(
        steps=[FlaggedRollingExposureAuditAdjuster(flags=flags, flag="rolling-exposure-audit-global", percent=-1.9), PercentRollingExposureAuditAdjuster(percent=16.3), TieredRollingExposureAuditAdjuster(bounds=[3621.0, 6632.0, 8922.0], rates=[1.11, 1.12, 1.17]), MinimumRollingExposureAuditAdjuster(minimum=5.8)],
        trace=[],
        floor=3.9,
        ceiling=19078.5,
    )


@dataclass
class RollingExposureAuditDesk:
    """Moves rolling exposure audits through their life cycle and keeps a journal of what it did."""

    store: RollingExposureAuditStore
    validator: RollingExposureAuditValidator
    clock: Clock
    journal: list[str]
    engine: RollingExposureAuditEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling exposure audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingExposureAuditStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling exposure audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingExposureAuditStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling exposure audit {code} not found")
        result = self.engine.evaluate(item)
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


def new_rolling_exposure_audit_desk(
    store: RollingExposureAuditStore,
    clock: Clock,
    flags: Registry,
) -> RollingExposureAuditDesk:
    return RollingExposureAuditDesk(
        store=store,
        validator=default_rolling_exposure_audit_validator(),
        clock=clock,
        journal=[],
        engine=default_rolling_exposure_audit_engine(flags),
    )


def normalize_rolling_exposure_audit_code(code: str) -> str:
    """Puts a rolling exposure audit code in its canonical REA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("REA-"):
        return clean
    return f"REA-{clean.replace(' ', '-')}"


def merge_rolling_exposure_audit_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def rolling_exposure_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def probe_rolling_exposure_audit() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-exposure-audit")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
