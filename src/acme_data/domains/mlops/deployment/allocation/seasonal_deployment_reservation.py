"""Seasonal deployment reservations: the record, its validation rules, stores, calculation, views, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class SeasonalDeploymentReservationStatus(StrEnum):
    """Where a seasonal deployment reservation is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class SeasonalDeploymentReservation:
    """One seasonal deployment reservation, with what the planners need to act on it."""

    code: str
    label: str
    batch_size: int
    archived: bool
    threshold: float
    sample_rate: float
    freshness_hours: int
    status: SeasonalDeploymentReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalDeploymentReservationStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: SeasonalDeploymentReservationStatus) -> bool:
        match self.status:
            case SeasonalDeploymentReservationStatus.IDLE:
                match next_:
                    case SeasonalDeploymentReservationStatus.READY:
                        return True
                return False
            case SeasonalDeploymentReservationStatus.WARMING:
                return next_ == SeasonalDeploymentReservationStatus.STOPPED
            case SeasonalDeploymentReservationStatus.READY:
                match next_:
                    case SeasonalDeploymentReservationStatus.DRAINING | SeasonalDeploymentReservationStatus.STOPPED:
                        return True
                return False
            case SeasonalDeploymentReservationStatus.DRAINING:
                match next_:
                    case SeasonalDeploymentReservationStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalDeploymentReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal deployment reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def effective_total(self) -> float:
        return round(self.sample_rate - float(self.freshness_hours), 2)

    def copy(self) -> SeasonalDeploymentReservation:
        return SeasonalDeploymentReservation(
            code=self.code,
            label=self.label,
            batch_size=self.batch_size,
            archived=self.archived,
            threshold=self.threshold,
            sample_rate=self.sample_rate,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_seasonal_deployment_reservation(code: str, label: str) -> SeasonalDeploymentReservation:
    """Starts a seasonal deployment reservation in status idle."""
    return SeasonalDeploymentReservation(
        code=code,
        label=label,
        batch_size=0,
        archived=False,
        threshold=0.0,
        sample_rate=0.0,
        freshness_hours=0,
        status=SeasonalDeploymentReservationStatus.IDLE,
    )


class SeasonalDeploymentReservationRule(Protocol):
    """A rule a seasonal deployment reservation must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalDeploymentReservation) -> list[str]: ...


@dataclass
class SeasonalDeploymentReservationSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalDeploymentReservation) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalDeploymentReservationCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalDeploymentReservation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalDeploymentReservationRequiredLabelRule:
    message: str

    def check(self, item: SeasonalDeploymentReservation) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalDeploymentReservationBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalDeploymentReservation) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class SeasonalDeploymentReservationAllowedCodeRule:
    allowed: list[str]

    def check(self, item: SeasonalDeploymentReservation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is not allowed"]
        return []


@dataclass
class SeasonalDeploymentReservationValidator:
    """Runs every rule of a seasonal deployment reservation."""

    rules: list[SeasonalDeploymentReservationRule]

    def validate(self, item: SeasonalDeploymentReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalDeploymentReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalDeploymentReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_deployment_reservation_validator() -> SeasonalDeploymentReservationValidator:
    return SeasonalDeploymentReservationValidator(
        rules=[SeasonalDeploymentReservationSampleRateRangeRule(min=3.9, max=2974.5), SeasonalDeploymentReservationCodePrefixRule(prefix="ACM"), SeasonalDeploymentReservationRequiredLabelRule(message="seasonal deployment reservation needs a value"), SeasonalDeploymentReservationBatchSizeRangeRule(min=255, max=86400), SeasonalDeploymentReservationAllowedCodeRule(allowed=["global", "legacy"])],
    )


class SeasonalDeploymentReservationStore(Protocol):
    """Keeps seasonal deployment reservations by code."""

    def find(self, code: str) -> SeasonalDeploymentReservation | None: ...

    def save(self, item: SeasonalDeploymentReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalDeploymentReservation]: ...


@dataclass
class MemorySeasonalDeploymentReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalDeploymentReservation]
    order: list[str]

    def find(self, code: str) -> SeasonalDeploymentReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalDeploymentReservation) -> None:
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

    def list(self) -> list[SeasonalDeploymentReservation]:
        out: list[SeasonalDeploymentReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_deployment_reservation_store() -> SeasonalDeploymentReservationStore:
    return MemorySeasonalDeploymentReservationStore(items={}, order=[])


@dataclass
class CachedSeasonalDeploymentReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalDeploymentReservationStore
    entries: dict[str, SeasonalDeploymentReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalDeploymentReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalDeploymentReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalDeploymentReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalDeploymentReservation]:
        return self.inner.list()


def new_cached_seasonal_deployment_reservation_store(
    inner: MemorySeasonalDeploymentReservationStore,
    ttl: int,
    clock: Clock,
) -> SeasonalDeploymentReservationStore:
    return CachedSeasonalDeploymentReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalDeploymentReservationQuery:
    """Selects seasonal deployment reservations. Empty fields match all."""

    label: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalDeploymentReservation) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalDeploymentReservation]) -> list[SeasonalDeploymentReservation]:
        matched: list[SeasonalDeploymentReservation] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_deployment_reservations(
    store: SeasonalDeploymentReservationStore,
    query: SeasonalDeploymentReservationQuery,
) -> list[SeasonalDeploymentReservation]:
    return query.apply(store.list())


class SeasonalDeploymentReservationAdjuster(Protocol):
    """One step of the seasonal deployment reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalDeploymentReservation, value: float) -> float: ...


@dataclass
class FlaggedSeasonalDeploymentReservationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalDeploymentReservation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumSeasonalDeploymentReservationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalDeploymentReservation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapSeasonalDeploymentReservationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalDeploymentReservation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SeasonalDeploymentReservationEngine:
    """Runs the seasonal deployment reservation steps in order and keeps a trace of each."""

    steps: list[SeasonalDeploymentReservationAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SeasonalDeploymentReservation) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalDeploymentReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_seasonal_deployment_reservation_engine(flags: Registry) -> SeasonalDeploymentReservationEngine:
    return SeasonalDeploymentReservationEngine(
        steps=[FlaggedSeasonalDeploymentReservationAdjuster(flags=flags, flag="seasonal-deployment-reservation-batched", percent=8.0), MinimumSeasonalDeploymentReservationAdjuster(minimum=43.8), CapSeasonalDeploymentReservationAdjuster(cap=37219.0)],
        trace=[],
        floor=4.4,
        ceiling=35221.4,
    )


@dataclass
class SeasonalDeploymentReservationView:
    """How screens and exports show a seasonal deployment reservation."""

    code: str
    label: str
    batch_size: str
    archived: str
    threshold: str
    sample_rate: str
    freshness_hours: str
    status_label: str


def to_seasonal_deployment_reservation_view(
    item: SeasonalDeploymentReservation,
) -> SeasonalDeploymentReservationView:
    return SeasonalDeploymentReservationView(
        code=item.code,
        label=item.label,
        batch_size=str(item.batch_size),
        archived=f"{item.archived}",
        threshold=format(item.threshold, ".2f"),
        sample_rate=format(item.sample_rate, ".2f"),
        freshness_hours=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_deployment_reservation_views(
    items: list[SeasonalDeploymentReservation],
) -> list[SeasonalDeploymentReservationView]:
    views: list[SeasonalDeploymentReservationView] = []
    for item in items:
        views.append(to_seasonal_deployment_reservation_view(item))
    return views


def sum_seasonal_deployment_reservation_view(view: SeasonalDeploymentReservationView) -> float:
    parsed_batch_size = int(view.batch_size)
    parsed_threshold = float(view.threshold)
    parsed_sample_rate = float(view.sample_rate)
    return float(parsed_batch_size) + parsed_threshold + parsed_sample_rate


@dataclass
class SeasonalDeploymentReservationDesk:
    """Moves seasonal deployment reservations through their life cycle and keeps a journal of what it did."""

    store: SeasonalDeploymentReservationStore
    validator: SeasonalDeploymentReservationValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalDeploymentReservationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal deployment reservation {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalDeploymentReservationStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal deployment reservation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalDeploymentReservationStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal deployment reservation {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_seasonal_deployment_reservation_desk(
    store: SeasonalDeploymentReservationStore,
    clock: Clock,
    flags: Registry,
) -> SeasonalDeploymentReservationDesk:
    return SeasonalDeploymentReservationDesk(
        store=store,
        validator=default_seasonal_deployment_reservation_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_deployment_reservation_engine(flags),
    )


def seasonal_deployment_reservation_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def merge_seasonal_deployment_reservation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
