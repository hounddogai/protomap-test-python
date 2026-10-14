"""Pending rollback exceptions: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.rollback.rollback_adjustment.legacy_rollback_adjustment import (
    LegacyRollbackAdjustment,
    legacy_rollback_adjustment_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class PendingRollbackExceptionStatus(StrEnum):
    """Where a pending rollback exception is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PendingRollbackException:
    """A pending rollback exception. Its code is unique within a tenant."""

    code: str
    label: str
    bytes_scanned: int
    maximum: float
    watermark: int
    status: PendingRollbackExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingRollbackExceptionStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PendingRollbackExceptionStatus) -> bool:
        match self.status:
            case PendingRollbackExceptionStatus.DRAFT:
                match next_:
                    case PendingRollbackExceptionStatus.ACTIVE | PendingRollbackExceptionStatus.CLOSED:
                        return True
                return False
            case PendingRollbackExceptionStatus.PENDING:
                match next_:
                    case PendingRollbackExceptionStatus.SUSPENDED | PendingRollbackExceptionStatus.CLOSED:
                        return True
                return False
            case PendingRollbackExceptionStatus.ACTIVE:
                match next_:
                    case PendingRollbackExceptionStatus.SUSPENDED | PendingRollbackExceptionStatus.CLOSED:
                        return True
                return False
            case PendingRollbackExceptionStatus.SUSPENDED:
                return next_ == PendingRollbackExceptionStatus.CLOSED
        return False

    def move_to(self, next_: PendingRollbackExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending rollback exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'pending rollback exception'} {self.code}"

    def effective_exposure(self) -> float:
        return round(float(self.bytes_scanned) - float(self.watermark), 2)

    def copy(self) -> PendingRollbackException:
        return PendingRollbackException(
            code=self.code,
            label=self.label,
            bytes_scanned=self.bytes_scanned,
            maximum=self.maximum,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_pending_rollback_exception(code: str, label: str) -> PendingRollbackException:
    """Starts a pending rollback exception in status draft."""
    return PendingRollbackException(
        code=code,
        label=label,
        bytes_scanned=0,
        maximum=0.0,
        watermark=0,
        status=PendingRollbackExceptionStatus.DRAFT,
    )


class PendingRollbackExceptionRule(Protocol):
    """A rule a pending rollback exception must pass. Check returns its problems, or none."""

    def check(self, item: PendingRollbackException) -> list[str]: ...


@dataclass
class PendingRollbackExceptionCodeLengthRule:
    max_length: int

    def check(self, item: PendingRollbackException) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingRollbackExceptionMaximumRangeRule:
    min: float
    max: float

    def check(self, item: PendingRollbackException) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingRollbackExceptionLabelLengthRule:
    max_length: int

    def check(self, item: PendingRollbackException) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingRollbackExceptionBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: PendingRollbackException) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingRollbackExceptionCodePrefixRule:
    prefix: str

    def check(self, item: PendingRollbackException) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingRollbackExceptionRequiredLabelRule:
    message: str

    def check(self, item: PendingRollbackException) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingRollbackExceptionValidator:
    """Runs every rule of a pending rollback exception."""

    rules: list[PendingRollbackExceptionRule]

    def validate(self, item: PendingRollbackException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingRollbackException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingRollbackException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_rollback_exception_validator() -> PendingRollbackExceptionValidator:
    return PendingRollbackExceptionValidator(
        rules=[PendingRollbackExceptionCodeLengthRule(max_length=120), PendingRollbackExceptionMaximumRangeRule(min=4.5, max=2580.0), PendingRollbackExceptionLabelLengthRule(max_length=80), PendingRollbackExceptionBytesScannedRangeRule(min=32, max=86400), PendingRollbackExceptionCodePrefixRule(prefix="X"), PendingRollbackExceptionRequiredLabelRule(message="pending rollback exception needs this field")],
    )


class PendingRollbackExceptionStore(Protocol):
    """Keeps pending rollback exceptions by code."""

    def find(self, code: str) -> PendingRollbackException | None: ...

    def save(self, item: PendingRollbackException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingRollbackException]: ...


@dataclass
class MemoryPendingRollbackExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingRollbackException]
    order: list[str]

    def find(self, code: str) -> PendingRollbackException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingRollbackException) -> None:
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

    def list(self) -> list[PendingRollbackException]:
        out: list[PendingRollbackException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_rollback_exception_store() -> PendingRollbackExceptionStore:
    return MemoryPendingRollbackExceptionStore(items={}, order=[])


@dataclass
class CachedPendingRollbackExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingRollbackExceptionStore
    entries: dict[str, PendingRollbackException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingRollbackException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingRollbackException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingRollbackException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingRollbackException]:
        return self.inner.list()


def new_cached_pending_rollback_exception_store(
    inner: MemoryPendingRollbackExceptionStore,
    ttl: int,
    clock: Clock,
) -> PendingRollbackExceptionStore:
    return CachedPendingRollbackExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingRollbackExceptionQuery:
    """Selects pending rollback exceptions. Empty fields match all."""

    label: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingRollbackException) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingRollbackException]) -> list[PendingRollbackException]:
        matched: list[PendingRollbackException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_rollback_exceptions(
    store: PendingRollbackExceptionStore,
    query: PendingRollbackExceptionQuery,
) -> list[PendingRollbackException]:
    return query.apply(store.list())


class PendingRollbackExceptionAdjuster(Protocol):
    """One step of the pending rollback exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingRollbackException, value: float) -> float: ...


@dataclass
class MinimumPendingRollbackExceptionAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingRollbackException, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LabelPendingRollbackExceptionAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: PendingRollbackException, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapPendingRollbackExceptionAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingRollbackException, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedPendingRollbackExceptionAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingRollbackException, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PendingRollbackExceptionWatermarkOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus watermark times {self.weight}"

    def adjust(self, item: PendingRollbackException, value: float) -> float:
        return value + float(item.watermark) * self.weight


@dataclass
class PercentPendingRollbackExceptionAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingRollbackException, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PendingRollbackExceptionEngine:
    """Runs the pending rollback exception steps in order and keeps a trace of each."""

    steps: list[PendingRollbackExceptionAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PendingRollbackException) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[PendingRollbackException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_pending_rollback_exception_engine(flags: Registry) -> PendingRollbackExceptionEngine:
    return PendingRollbackExceptionEngine(
        steps=[MinimumPendingRollbackExceptionAdjuster(minimum=36.1), LabelPendingRollbackExceptionAdjuster(factors={"online": 0.74, "retail": 1.09}), CapPendingRollbackExceptionAdjuster(cap=17652.0), FlaggedPendingRollbackExceptionAdjuster(flags=flags, flag="pending-rollback-exception-batched", percent=7.4), PendingRollbackExceptionWatermarkOffsetAdjuster(weight=0.66), PercentPendingRollbackExceptionAdjuster(percent=-12.0)],
        trace=[],
        floor=0.2,
        ceiling=38559.1,
    )


@dataclass
class PendingRollbackExceptionService:
    """Moves pending rollback exceptions through their life cycle and keeps a journal of what it did."""

    store: PendingRollbackExceptionStore
    validator: PendingRollbackExceptionValidator
    clock: Clock
    journal: list[str]
    engine: PendingRollbackExceptionEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending rollback exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingRollbackExceptionStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending rollback exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingRollbackExceptionStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending rollback exception {code} not found")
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


def new_pending_rollback_exception_service(
    store: PendingRollbackExceptionStore,
    clock: Clock,
    flags: Registry,
) -> PendingRollbackExceptionService:
    return PendingRollbackExceptionService(
        store=store,
        validator=default_pending_rollback_exception_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_rollback_exception_engine(flags),
    )


def probe_pending_rollback_exception() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-rollback-exception")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_pending_rollback_exception(score: float) -> str:
    """Names the band a pending rollback exception score falls in."""
    if score < 3.6:
        return "watch"
    if score < 13.4:
        return "high"
    return "elevated"


def pending_rollback_exception_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def summarize_legacy_rollback_adjustments_for_exception(items: list[LegacyRollbackAdjustment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_pending_rollback_exceptions_from_adjustment(
    items: list[LegacyRollbackAdjustment],
) -> list[PendingRollbackException]:
    out: list[PendingRollbackException] = []
    for item in items:
        derived = new_pending_rollback_exception(item.code + "-copy", item.label())
        out.append(derived)
    return out


def summarize_pending_rollback_exception(item: PendingRollbackException) -> str:
    return legacy_rollback_adjustment_bucket(item.effective_exposure())
