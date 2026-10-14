"""Manual quarantine thresholds: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.incident.reservation.incident_reservation import IncidentReservation
from acme_data.domains.quality.incident.reservation.pending_incident_profile import pending_incident_profile_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ManualQuarantineThresholdStatus(StrEnum):
    """Where a manual quarantine threshold is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ManualQuarantineThreshold:
    """A manual quarantine threshold as the quarantine team keeps it."""

    code: str
    name: str
    accuracy: float
    capacity: int
    checksum: str
    version: int
    archived: bool
    status: ManualQuarantineThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualQuarantineThresholdStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ManualQuarantineThresholdStatus) -> bool:
        match self.status:
            case ManualQuarantineThresholdStatus.NEW:
                return next_ == ManualQuarantineThresholdStatus.FAILED
            case ManualQuarantineThresholdStatus.QUEUED:
                match next_:
                    case ManualQuarantineThresholdStatus.RUNNING | ManualQuarantineThresholdStatus.DONE:
                        return True
                return False
            case ManualQuarantineThresholdStatus.RUNNING:
                return next_ == ManualQuarantineThresholdStatus.DONE
            case ManualQuarantineThresholdStatus.DONE:
                return next_ == ManualQuarantineThresholdStatus.FAILED
        return False

    def move_to(self, next_: ManualQuarantineThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual quarantine threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def net_total(self) -> float:
        return round(self.accuracy - float(self.capacity), 2)

    def copy(self) -> ManualQuarantineThreshold:
        return ManualQuarantineThreshold(
            code=self.code,
            name=self.name,
            accuracy=self.accuracy,
            capacity=self.capacity,
            checksum=self.checksum,
            version=self.version,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_manual_quarantine_threshold(code: str, name: str) -> ManualQuarantineThreshold:
    """Starts a manual quarantine threshold in status new."""
    return ManualQuarantineThreshold(
        code=code,
        name=name,
        accuracy=0.0,
        capacity=0,
        checksum="",
        version=0,
        archived=False,
        status=ManualQuarantineThresholdStatus.NEW,
    )


class ManualQuarantineThresholdRule(Protocol):
    """A rule a manual quarantine threshold must pass. Check returns its problems, or none."""

    def check(self, item: ManualQuarantineThreshold) -> list[str]: ...


@dataclass
class ManualQuarantineThresholdRequiredCodeRule:
    message: str

    def check(self, item: ManualQuarantineThreshold) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualQuarantineThresholdAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: ManualQuarantineThreshold) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class ManualQuarantineThresholdRequiredChecksumRule:
    message: str

    def check(self, item: ManualQuarantineThreshold) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualQuarantineThresholdChecksumLengthRule:
    max_length: int

    def check(self, item: ManualQuarantineThreshold) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualQuarantineThresholdValidator:
    """Runs every rule of a manual quarantine threshold."""

    rules: list[ManualQuarantineThresholdRule]

    def validate(self, item: ManualQuarantineThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualQuarantineThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualQuarantineThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_quarantine_threshold_validator() -> ManualQuarantineThresholdValidator:
    return ManualQuarantineThresholdValidator(
        rules=[ManualQuarantineThresholdRequiredCodeRule(message="manual quarantine threshold needs this field"), ManualQuarantineThresholdAccuracyRangeRule(min=3.6, max=1554.8), ManualQuarantineThresholdRequiredChecksumRule(message="manual quarantine threshold needs a value"), ManualQuarantineThresholdChecksumLengthRule(max_length=255)],
    )


class ManualQuarantineThresholdStore(Protocol):
    """Keeps manual quarantine thresholds by code."""

    def find(self, code: str) -> ManualQuarantineThreshold | None: ...

    def save(self, item: ManualQuarantineThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualQuarantineThreshold]: ...


@dataclass
class MemoryManualQuarantineThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualQuarantineThreshold]
    order: list[str]

    def find(self, code: str) -> ManualQuarantineThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualQuarantineThreshold) -> None:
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

    def list(self) -> list[ManualQuarantineThreshold]:
        out: list[ManualQuarantineThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_quarantine_threshold_store() -> ManualQuarantineThresholdStore:
    return MemoryManualQuarantineThresholdStore(items={}, order=[])


@dataclass
class CachedManualQuarantineThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualQuarantineThresholdStore
    entries: dict[str, ManualQuarantineThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualQuarantineThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualQuarantineThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualQuarantineThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualQuarantineThreshold]:
        return self.inner.list()


def new_cached_manual_quarantine_threshold_store(
    inner: MemoryManualQuarantineThresholdStore,
    ttl: int,
    clock: Clock,
) -> ManualQuarantineThresholdStore:
    return CachedManualQuarantineThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualQuarantineThresholdQuery:
    """Selects manual quarantine thresholds. Empty fields match all."""

    name: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualQuarantineThreshold) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualQuarantineThreshold]) -> list[ManualQuarantineThreshold]:
        matched: list[ManualQuarantineThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_quarantine_thresholds(
    store: ManualQuarantineThresholdStore,
    query: ManualQuarantineThresholdQuery,
) -> list[ManualQuarantineThreshold]:
    return query.apply(store.list())


class ManualQuarantineThresholdFactor(Protocol):
    """One step of the manual quarantine threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualQuarantineThreshold, value: float) -> float: ...


@dataclass
class TieredManualQuarantineThresholdAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualQuarantineThreshold, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentManualQuarantineThresholdAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualQuarantineThreshold, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualQuarantineThresholdVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: ManualQuarantineThreshold, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class NameManualQuarantineThresholdAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ManualQuarantineThreshold, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumManualQuarantineThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualQuarantineThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapManualQuarantineThresholdAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualQuarantineThreshold, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ManualQuarantineThresholdEngine:
    """Runs the manual quarantine threshold steps in order and keeps a trace of each."""

    steps: list[ManualQuarantineThresholdFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ManualQuarantineThreshold) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualQuarantineThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_manual_quarantine_threshold_engine() -> ManualQuarantineThresholdEngine:
    return ManualQuarantineThresholdEngine(
        steps=[TieredManualQuarantineThresholdAdjuster(bounds=[449.0, 4579.0, 4856.0, 5371.0], rates=[1.03, 1.12, 1.19, 0.81]), PercentManualQuarantineThresholdAdjuster(percent=-20.3), ManualQuarantineThresholdVersionOffsetAdjuster(weight=0.27), NameManualQuarantineThresholdAdjuster(factors={"south": 0.78, "east": 0.95}), MinimumManualQuarantineThresholdAdjuster(minimum=0.2), CapManualQuarantineThresholdAdjuster(cap=35869.0)],
        trace=[],
        floor=1.3,
        ceiling=62487.2,
    )


@dataclass
class ManualQuarantineThresholdManager:
    """Moves manual quarantine thresholds through their life cycle and keeps a journal of what it did."""

    store: ManualQuarantineThresholdStore
    validator: ManualQuarantineThresholdValidator
    clock: Clock
    journal: list[str]
    engine: ManualQuarantineThresholdEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual quarantine threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualQuarantineThresholdStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual quarantine threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualQuarantineThresholdStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual quarantine threshold {code} not found")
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


def new_manual_quarantine_threshold_manager(
    store: ManualQuarantineThresholdStore,
    clock: Clock,
) -> ManualQuarantineThresholdManager:
    return ManualQuarantineThresholdManager(
        store=store,
        validator=default_manual_quarantine_threshold_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_quarantine_threshold_engine(),
    )


def probe_manual_quarantine_threshold() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-quarantine-threshold")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_manual_quarantine_threshold_code(code: str) -> str:
    """Puts a manual quarantine threshold code in its canonical MQT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MQT-"):
        return clean
    return f"MQT-{clean.replace(' ', '-')}"


def manual_quarantine_threshold_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 16937.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 16937.0:
            break
        spent += amount
        accepted += 1
    return accepted


def manual_quarantine_threshold_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def summarize_incident_reservations_for_threshold(items: list[IncidentReservation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_manual_quarantine_thresholds_from_reservation(
    items: list[IncidentReservation],
) -> list[ManualQuarantineThreshold]:
    out: list[ManualQuarantineThreshold] = []
    for item in items:
        derived = new_manual_quarantine_threshold(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def apply_manual_quarantine_threshold(item: ManualQuarantineThreshold) -> float:
    return pending_incident_profile_weight(6, True)
