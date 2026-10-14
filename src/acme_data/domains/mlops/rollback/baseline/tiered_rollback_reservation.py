"""Tiered rollback reservations: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class TieredRollbackReservationStatus(StrEnum):
    """Where a tiered rollback reservation is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class TieredRollbackReservation:
    """One tiered rollback reservation, with what the planners need to act on it."""

    code: str
    label: str
    description: str
    sequence: int
    notes: str
    version: int
    window_days: int
    summary: str
    threshold: float
    status: TieredRollbackReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredRollbackReservationStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: TieredRollbackReservationStatus) -> bool:
        match self.status:
            case TieredRollbackReservationStatus.DRAFT:
                return next_ == TieredRollbackReservationStatus.PENDING
            case TieredRollbackReservationStatus.PENDING:
                match next_:
                    case TieredRollbackReservationStatus.SUSPENDED | TieredRollbackReservationStatus.CLOSED:
                        return True
                return False
            case TieredRollbackReservationStatus.ACTIVE:
                return next_ == TieredRollbackReservationStatus.SUSPENDED or next_ == TieredRollbackReservationStatus.CLOSED
            case TieredRollbackReservationStatus.SUSPENDED:
                return next_ == TieredRollbackReservationStatus.CLOSED
        return False

    def move_to(self, next_: TieredRollbackReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered rollback reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{'tiered rollback reservation'} {self.code}"

    def adjusted_value(self) -> float:
        return round(float(self.version) * float(self.window_days), 2)

    def copy(self) -> TieredRollbackReservation:
        return TieredRollbackReservation(
            code=self.code,
            label=self.label,
            description=self.description,
            sequence=self.sequence,
            notes=self.notes,
            version=self.version,
            window_days=self.window_days,
            summary=self.summary,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_tiered_rollback_reservation(code: str, label: str) -> TieredRollbackReservation:
    """Starts a tiered rollback reservation in status draft."""
    return TieredRollbackReservation(
        code=code,
        label=label,
        description="",
        sequence=0,
        notes="",
        version=0,
        window_days=0,
        summary="",
        threshold=0.0,
        status=TieredRollbackReservationStatus.DRAFT,
    )


class TieredRollbackReservationRule(Protocol):
    """A rule a tiered rollback reservation must pass. Check returns its problems, or none."""

    def check(self, item: TieredRollbackReservation) -> list[str]: ...


@dataclass
class TieredRollbackReservationNotesLengthRule:
    max_length: int

    def check(self, item: TieredRollbackReservation) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredRollbackReservationCodePrefixRule:
    prefix: str

    def check(self, item: TieredRollbackReservation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredRollbackReservationRequiredDescriptionRule:
    message: str

    def check(self, item: TieredRollbackReservation) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredRollbackReservationRequiredLabelRule:
    message: str

    def check(self, item: TieredRollbackReservation) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredRollbackReservationThresholdRangeRule:
    min: float
    max: float

    def check(self, item: TieredRollbackReservation) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class TieredRollbackReservationAllowedNotesRule:
    allowed: list[str]

    def check(self, item: TieredRollbackReservation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.notes) in self.allowed:
            return [f"notes {item.notes} is inconsistent"]
        return []


@dataclass
class TieredRollbackReservationValidator:
    """Runs every rule of a tiered rollback reservation."""

    rules: list[TieredRollbackReservationRule]

    def validate(self, item: TieredRollbackReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredRollbackReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredRollbackReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_rollback_reservation_validator() -> TieredRollbackReservationValidator:
    return TieredRollbackReservationValidator(
        rules=[TieredRollbackReservationNotesLengthRule(max_length=1000), TieredRollbackReservationCodePrefixRule(prefix="OPS"), TieredRollbackReservationRequiredDescriptionRule(message="tiered rollback reservation needs an entry"), TieredRollbackReservationRequiredLabelRule(message="tiered rollback reservation needs a value"), TieredRollbackReservationThresholdRangeRule(min=0.2, max=3509.8), TieredRollbackReservationAllowedNotesRule(allowed=[])],
    )


class TieredRollbackReservationStore(Protocol):
    """Keeps tiered rollback reservations by code."""

    def find(self, code: str) -> TieredRollbackReservation | None: ...

    def save(self, item: TieredRollbackReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredRollbackReservation]: ...


@dataclass
class MemoryTieredRollbackReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredRollbackReservation]
    order: list[str]

    def find(self, code: str) -> TieredRollbackReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredRollbackReservation) -> None:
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

    def list(self) -> list[TieredRollbackReservation]:
        out: list[TieredRollbackReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_rollback_reservation_store() -> TieredRollbackReservationStore:
    return MemoryTieredRollbackReservationStore(items={}, order=[])


@dataclass
class CachedTieredRollbackReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredRollbackReservationStore
    entries: dict[str, TieredRollbackReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredRollbackReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredRollbackReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredRollbackReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredRollbackReservation]:
        return self.inner.list()


def new_cached_tiered_rollback_reservation_store(
    inner: MemoryTieredRollbackReservationStore,
    ttl: int,
    clock: Clock,
) -> TieredRollbackReservationStore:
    return CachedTieredRollbackReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredRollbackReservationQuery:
    """Selects tiered rollback reservations. Empty fields match all."""

    label: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredRollbackReservation) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredRollbackReservation]) -> list[TieredRollbackReservation]:
        matched: list[TieredRollbackReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_rollback_reservations(
    store: TieredRollbackReservationStore,
    query: TieredRollbackReservationQuery,
) -> list[TieredRollbackReservation]:
    return query.apply(store.list())


class TieredRollbackReservationAdjuster(Protocol):
    """One step of the tiered rollback reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredRollbackReservation, value: float) -> float: ...


@dataclass
class RoundingTieredRollbackReservationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredRollbackReservation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LabelTieredRollbackReservationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: TieredRollbackReservation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedTieredRollbackReservationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredRollbackReservation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapTieredRollbackReservationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredRollbackReservation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumTieredRollbackReservationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredRollbackReservation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredRollbackReservationEngine:
    """Runs the tiered rollback reservation steps in order and keeps a trace of each."""

    steps: list[TieredRollbackReservationAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: TieredRollbackReservation) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredRollbackReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_tiered_rollback_reservation_engine(flags: Registry) -> TieredRollbackReservationEngine:
    return TieredRollbackReservationEngine(
        steps=[RoundingTieredRollbackReservationAdjuster(step=0.25), LabelTieredRollbackReservationAdjuster(factors={"west": 1.27, "retail": 0.79, "online": 1.24}), FlaggedTieredRollbackReservationAdjuster(flags=flags, flag="tiered-rollback-reservation-primary", percent=4.1), CapTieredRollbackReservationAdjuster(cap=34322.0), MinimumTieredRollbackReservationAdjuster(minimum=0.4)],
        trace=[],
        floor=4.3,
        ceiling=10084.2,
    )


@dataclass
class TieredRollbackReservationView:
    """How screens and exports show a tiered rollback reservation."""

    code: str
    label: str
    description_text: str
    sequence_text: str
    notes_text: str
    version: str
    window_days: str
    summary_text: str
    threshold_text: str
    status_label: str


def to_tiered_rollback_reservation_view(item: TieredRollbackReservation) -> TieredRollbackReservationView:
    return TieredRollbackReservationView(
        code=item.code,
        label=item.label,
        description_text=item.description,
        sequence_text=str(item.sequence),
        notes_text=truncate(item.notes, 80),
        version=str(item.version),
        window_days=str(item.window_days),
        summary_text=truncate(item.summary, 40),
        threshold_text=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_rollback_reservation_views(
    items: list[TieredRollbackReservation],
) -> list[TieredRollbackReservationView]:
    views: list[TieredRollbackReservationView] = []
    for item in items:
        views.append(to_tiered_rollback_reservation_view(item))
    return views


def sum_tiered_rollback_reservation_view(view: TieredRollbackReservationView) -> float:
    parsed_sequence = int(view.sequence_text)
    parsed_version = int(view.version)
    parsed_window_days = int(view.window_days)
    return float(parsed_sequence) + float(parsed_version) + float(parsed_window_days)


@dataclass
class TieredRollbackReservationCoordinator:
    """Moves tiered rollback reservations through their life cycle and keeps a journal of what it did."""

    store: TieredRollbackReservationStore
    validator: TieredRollbackReservationValidator
    clock: Clock
    journal: list[str]
    engine: TieredRollbackReservationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered rollback reservation {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredRollbackReservationStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered rollback reservation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredRollbackReservationStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered rollback reservation {code} not found")
        result = self.engine.price(item)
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


def new_tiered_rollback_reservation_coordinator(
    store: TieredRollbackReservationStore,
    clock: Clock,
    flags: Registry,
) -> TieredRollbackReservationCoordinator:
    return TieredRollbackReservationCoordinator(
        store=store,
        validator=default_tiered_rollback_reservation_validator(),
        clock=clock,
        journal=[],
        engine=default_tiered_rollback_reservation_engine(flags),
    )


def probe_tiered_rollback_reservation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-rollback-reservation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def tiered_rollback_reservation_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def normalize_tiered_rollback_reservation_code(code: str) -> str:
    """Puts a tiered rollback reservation code in its canonical TRR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TRR-"):
        return clean
    return f"TRR-{clean.replace(' ', '-')}"


def tiered_rollback_reservation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600
