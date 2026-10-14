"""Profile reservations: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ProfileReservationStatus(StrEnum):
    """Where a profile reservation is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ProfileReservation:
    """The record of a profile reservation and its current status."""

    code: str
    name: str
    title: str
    maximum: float
    bytes_scanned: int
    null_ratio: float
    capacity: int
    status: ProfileReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ProfileReservationStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ProfileReservationStatus) -> bool:
        match self.status:
            case ProfileReservationStatus.REQUESTED:
                match next_:
                    case ProfileReservationStatus.GRANTED | ProfileReservationStatus.EXPIRED:
                        return True
                return False
            case ProfileReservationStatus.GRANTED:
                return next_ == ProfileReservationStatus.REVOKED
            case ProfileReservationStatus.REVOKED:
                return next_ == ProfileReservationStatus.EXPIRED
        return False

    def move_to(self, next_: ProfileReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"profile reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def projected_total(self) -> float:
        return round(float(self.bytes_scanned) - self.null_ratio, 2)

    def copy(self) -> ProfileReservation:
        return ProfileReservation(
            code=self.code,
            name=self.name,
            title=self.title,
            maximum=self.maximum,
            bytes_scanned=self.bytes_scanned,
            null_ratio=self.null_ratio,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_profile_reservation(code: str, name: str) -> ProfileReservation:
    """Starts a profile reservation in status requested."""
    return ProfileReservation(
        code=code,
        name=name,
        title="",
        maximum=0.0,
        bytes_scanned=0,
        null_ratio=0.0,
        capacity=0,
        status=ProfileReservationStatus.REQUESTED,
    )


class ProfileReservationRule(Protocol):
    """A rule a profile reservation must pass. Check returns its problems, or none."""

    def check(self, item: ProfileReservation) -> list[str]: ...


@dataclass
class ProfileReservationCodePrefixRule:
    prefix: str

    def check(self, item: ProfileReservation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ProfileReservationTitleLengthRule:
    max_length: int

    def check(self, item: ProfileReservation) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ProfileReservationRequiredCodeRule:
    message: str

    def check(self, item: ProfileReservation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ProfileReservationCapacityRangeRule:
    min: int
    max: int

    def check(self, item: ProfileReservation) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ProfileReservationMaximumRangeRule:
    min: float
    max: float

    def check(self, item: ProfileReservation) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class ProfileReservationBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: ProfileReservation) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ProfileReservationValidator:
    """Runs every rule of a profile reservation."""

    rules: list[ProfileReservationRule]

    def validate(self, item: ProfileReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ProfileReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ProfileReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_profile_reservation_validator() -> ProfileReservationValidator:
    return ProfileReservationValidator(
        rules=[ProfileReservationCodePrefixRule(prefix="OPS"), ProfileReservationTitleLengthRule(max_length=32), ProfileReservationRequiredCodeRule(message="profile reservation needs a value"), ProfileReservationCapacityRangeRule(min=16, max=3600), ProfileReservationMaximumRangeRule(min=3.4, max=1597.9), ProfileReservationBytesScannedRangeRule(min=64, max=3600)],
    )


class ProfileReservationStore(Protocol):
    """Keeps profile reservations by code."""

    def find(self, code: str) -> ProfileReservation | None: ...

    def save(self, item: ProfileReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ProfileReservation]: ...


@dataclass
class MemoryProfileReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ProfileReservation]
    order: list[str]

    def find(self, code: str) -> ProfileReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ProfileReservation) -> None:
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

    def list(self) -> list[ProfileReservation]:
        out: list[ProfileReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_profile_reservation_store() -> ProfileReservationStore:
    return MemoryProfileReservationStore(items={}, order=[])


@dataclass
class CachedProfileReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryProfileReservationStore
    entries: dict[str, ProfileReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ProfileReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ProfileReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ProfileReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ProfileReservation]:
        return self.inner.list()


def new_cached_profile_reservation_store(
    inner: MemoryProfileReservationStore,
    ttl: int,
    clock: Clock,
) -> ProfileReservationStore:
    return CachedProfileReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ProfileReservationQuery:
    """Selects profile reservations. Empty fields match all."""

    name: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: ProfileReservation) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ProfileReservation]) -> list[ProfileReservation]:
        matched: list[ProfileReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_profile_reservations(
    store: ProfileReservationStore,
    query: ProfileReservationQuery,
) -> list[ProfileReservation]:
    return query.apply(store.list())


class ProfileReservationStep(Protocol):
    """One step of the profile reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ProfileReservation, value: float) -> float: ...


@dataclass
class CapProfileReservationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ProfileReservation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentProfileReservationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ProfileReservation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumProfileReservationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ProfileReservation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ProfileReservationNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: ProfileReservation, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class TieredProfileReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ProfileReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ProfileReservationEngine:
    """Runs the profile reservation steps in order and keeps a trace of each."""

    steps: list[ProfileReservationStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ProfileReservation) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[ProfileReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_profile_reservation_engine() -> ProfileReservationEngine:
    return ProfileReservationEngine(
        steps=[CapProfileReservationAdjuster(cap=7143.0), PercentProfileReservationAdjuster(percent=13.7), MinimumProfileReservationAdjuster(minimum=2.3), ProfileReservationNullRatioOffsetAdjuster(weight=1.11), TieredProfileReservationAdjuster(bounds=[5929.0, 7560.0], rates=[0.87, 0.82])],
        trace=[],
        floor=1.5,
        ceiling=78740.3,
    )


@dataclass
class ProfileReservationReport:
    """Totals of profile reservations by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_profile_reservation_report(
    title: str,
    items: list[ProfileReservation],
    clock: Clock,
) -> ProfileReservationReport:
    groups: dict[str, list[ProfileReservation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ProfileReservation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return ProfileReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def profile_reservation_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def merge_profile_reservation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_profile_reservation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("profile-reservation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
