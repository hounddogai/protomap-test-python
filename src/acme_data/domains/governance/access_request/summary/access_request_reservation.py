"""Access request reservations: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class AccessRequestReservationStatus(StrEnum):
    """Where a access request reservation is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class AccessRequestReservation:
    """A access request reservation as the access request team keeps it."""

    code: str
    label: str
    retries: int
    version: int
    accuracy: float
    window_days: int
    weight: float
    grace_days: int
    status: AccessRequestReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AccessRequestReservationStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: AccessRequestReservationStatus) -> bool:
        match self.status:
            case AccessRequestReservationStatus.CREATED:
                match next_:
                    case AccessRequestReservationStatus.VALIDATED | AccessRequestReservationStatus.PUBLISHED:
                        return True
                return False
            case AccessRequestReservationStatus.VALIDATED:
                match next_:
                    case AccessRequestReservationStatus.RETIRED:
                        return True
                return False
            case AccessRequestReservationStatus.PUBLISHED:
                match next_:
                    case AccessRequestReservationStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: AccessRequestReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"access request reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_volume(self) -> float:
        return round(self.weight - float(self.window_days), 2)

    def copy(self) -> AccessRequestReservation:
        return AccessRequestReservation(
            code=self.code,
            label=self.label,
            retries=self.retries,
            version=self.version,
            accuracy=self.accuracy,
            window_days=self.window_days,
            weight=self.weight,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_access_request_reservation(code: str, label: str) -> AccessRequestReservation:
    """Starts a access request reservation in status created."""
    return AccessRequestReservation(
        code=code,
        label=label,
        retries=0,
        version=0,
        accuracy=0.0,
        window_days=0,
        weight=0.0,
        grace_days=0,
        status=AccessRequestReservationStatus.CREATED,
    )


class AccessRequestReservationRule(Protocol):
    """A rule a access request reservation must pass. Check returns its problems, or none."""

    def check(self, item: AccessRequestReservation) -> list[str]: ...


@dataclass
class AccessRequestReservationRetriesRangeRule:
    min: int
    max: int

    def check(self, item: AccessRequestReservation) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AccessRequestReservationWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: AccessRequestReservation) -> list[str]:
        value = item.window_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"window days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"window days {value} is above {self.max}")
        return problems


@dataclass
class AccessRequestReservationRequiredCodeRule:
    message: str

    def check(self, item: AccessRequestReservation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AccessRequestReservationLabelLengthRule:
    max_length: int

    def check(self, item: AccessRequestReservation) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AccessRequestReservationCodePrefixRule:
    prefix: str

    def check(self, item: AccessRequestReservation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AccessRequestReservationValidator:
    """Runs every rule of a access request reservation."""

    rules: list[AccessRequestReservationRule]

    def validate(self, item: AccessRequestReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AccessRequestReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AccessRequestReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_access_request_reservation_validator() -> AccessRequestReservationValidator:
    return AccessRequestReservationValidator(
        rules=[AccessRequestReservationRetriesRangeRule(min=1000, max=86400), AccessRequestReservationWindowDaysRangeRule(min=16, max=32), AccessRequestReservationRequiredCodeRule(message="access request reservation needs this field"), AccessRequestReservationLabelLengthRule(max_length=255), AccessRequestReservationCodePrefixRule(prefix="OPS")],
    )


class AccessRequestReservationStore(Protocol):
    """Keeps access request reservations by code."""

    def find(self, code: str) -> AccessRequestReservation | None: ...

    def save(self, item: AccessRequestReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AccessRequestReservation]: ...


@dataclass
class MemoryAccessRequestReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AccessRequestReservation]
    order: list[str]

    def find(self, code: str) -> AccessRequestReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AccessRequestReservation) -> None:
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

    def list(self) -> list[AccessRequestReservation]:
        out: list[AccessRequestReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_access_request_reservation_store() -> AccessRequestReservationStore:
    return MemoryAccessRequestReservationStore(items={}, order=[])


@dataclass
class CachedAccessRequestReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAccessRequestReservationStore
    entries: dict[str, AccessRequestReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AccessRequestReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AccessRequestReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AccessRequestReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AccessRequestReservation]:
        return self.inner.list()


def new_cached_access_request_reservation_store(
    inner: MemoryAccessRequestReservationStore,
    ttl: int,
    clock: Clock,
) -> AccessRequestReservationStore:
    return CachedAccessRequestReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AccessRequestReservationQuery:
    """Selects access request reservations. Empty fields match all."""

    label: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: AccessRequestReservation) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AccessRequestReservation]) -> list[AccessRequestReservation]:
        matched: list[AccessRequestReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_access_request_reservations(
    store: AccessRequestReservationStore,
    query: AccessRequestReservationQuery,
) -> list[AccessRequestReservation]:
    return query.apply(store.list())


class AccessRequestReservationModifier(Protocol):
    """One step of the access request reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AccessRequestReservation, value: float) -> float: ...


@dataclass
class RoundingAccessRequestReservationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AccessRequestReservation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedAccessRequestReservationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AccessRequestReservation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AccessRequestReservationGraceDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus grace days times {self.weight}"

    def adjust(self, item: AccessRequestReservation, value: float) -> float:
        return value + float(item.grace_days) * self.weight


@dataclass
class CapAccessRequestReservationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AccessRequestReservation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class AccessRequestReservationEngine:
    """Runs the access request reservation steps in order and keeps a trace of each."""

    steps: list[AccessRequestReservationModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AccessRequestReservation) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AccessRequestReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_access_request_reservation_engine(flags: Registry) -> AccessRequestReservationEngine:
    return AccessRequestReservationEngine(
        steps=[RoundingAccessRequestReservationAdjuster(step=1.0), FlaggedAccessRequestReservationAdjuster(flags=flags, flag="access-request-reservation-regional", percent=1.3), AccessRequestReservationGraceDaysOffsetAdjuster(weight=1.43), CapAccessRequestReservationAdjuster(cap=22712.0)],
        trace=[],
        floor=2.4,
        ceiling=36355.6,
    )


@dataclass
class AccessRequestReservationView:
    """How screens and exports show a access request reservation."""

    code: str
    label: str
    retries_text: str
    version: str
    accuracy: str
    window_days: str
    weight: str
    grace_days_text: str
    status_label: str


def to_access_request_reservation_view(item: AccessRequestReservation) -> AccessRequestReservationView:
    return AccessRequestReservationView(
        code=truncate(item.code, 120),
        label=item.label,
        retries_text=str(item.retries),
        version=str(item.version),
        accuracy=format(item.accuracy, ".2f"),
        window_days=str(item.window_days),
        weight=format(item.weight, ".2f"),
        grace_days_text=str(item.grace_days),
        status_label=f"{item.status}".upper(),
    )


def to_access_request_reservation_views(
    items: list[AccessRequestReservation],
) -> list[AccessRequestReservationView]:
    views: list[AccessRequestReservationView] = []
    for item in items:
        views.append(to_access_request_reservation_view(item))
    return views


def sum_access_request_reservation_view(view: AccessRequestReservationView) -> float:
    parsed_retries = int(view.retries_text)
    parsed_version = int(view.version)
    parsed_accuracy = float(view.accuracy)
    return float(parsed_retries) + float(parsed_version) + parsed_accuracy


def access_request_reservation_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_access_request_reservation(score: float) -> str:
    """Names the band a access request reservation score falls in."""
    if score < 1.5:
        return "low"
    if score < 34.7:
        return "high"
    if score < 62.0:
        return "medium"
    if score < 93.2:
        return "minimal"
    return "watch"


def access_request_reservation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 52618.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 52618.0:
            break
        spent += amount
        accepted += 1
    return accepted
