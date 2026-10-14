"""Regional chargeback reservations: the record, its validation rules, stores, calculation, views, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class RegionalChargebackReservationStatus(StrEnum):
    """Where a regional chargeback reservation is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RegionalChargebackReservation:
    """One regional chargeback reservation, with what the planners need to act on it."""

    code: str
    title: str
    channel: str
    sample_rate: float
    phone: str
    visible: bool
    ceiling: float
    currency: str
    approved: bool
    status: RegionalChargebackReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalChargebackReservationStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RegionalChargebackReservationStatus) -> bool:
        match self.status:
            case RegionalChargebackReservationStatus.PROPOSED:
                match next_:
                    case RegionalChargebackReservationStatus.APPROVED | RegionalChargebackReservationStatus.REJECTED:
                        return True
                return False
            case RegionalChargebackReservationStatus.APPROVED:
                return next_ == RegionalChargebackReservationStatus.REJECTED or next_ == RegionalChargebackReservationStatus.WITHDRAWN
            case RegionalChargebackReservationStatus.REJECTED:
                return next_ == RegionalChargebackReservationStatus.WITHDRAWN
        return False

    def move_to(self, next_: RegionalChargebackReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional chargeback reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def effective_total(self) -> float:
        return round(self.ceiling * self.sample_rate, 2)

    def copy(self) -> RegionalChargebackReservation:
        return RegionalChargebackReservation(
            code=self.code,
            title=self.title,
            channel=self.channel,
            sample_rate=self.sample_rate,
            phone=self.phone,
            visible=self.visible,
            ceiling=self.ceiling,
            currency=self.currency,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_regional_chargeback_reservation(code: str, title: str) -> RegionalChargebackReservation:
    """Starts a regional chargeback reservation in status proposed."""
    return RegionalChargebackReservation(
        code=code,
        title=title,
        channel="",
        sample_rate=0.0,
        phone="",
        visible=False,
        ceiling=0.0,
        currency="",
        approved=False,
        status=RegionalChargebackReservationStatus.PROPOSED,
    )


class RegionalChargebackReservationRule(Protocol):
    """A rule a regional chargeback reservation must pass. Check returns its problems, or none."""

    def check(self, item: RegionalChargebackReservation) -> list[str]: ...


@dataclass
class RegionalChargebackReservationRequiredChannelRule:
    message: str

    def check(self, item: RegionalChargebackReservation) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalChargebackReservationPhoneLengthRule:
    max_length: int

    def check(self, item: RegionalChargebackReservation) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalChargebackReservationCodePrefixRule:
    prefix: str

    def check(self, item: RegionalChargebackReservation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalChargebackReservationSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: RegionalChargebackReservation) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalChargebackReservationRequiredPhoneRule:
    message: str

    def check(self, item: RegionalChargebackReservation) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalChargebackReservationValidator:
    """Runs every rule of a regional chargeback reservation."""

    rules: list[RegionalChargebackReservationRule]

    def validate(self, item: RegionalChargebackReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalChargebackReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalChargebackReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_chargeback_reservation_validator() -> RegionalChargebackReservationValidator:
    return RegionalChargebackReservationValidator(
        rules=[RegionalChargebackReservationRequiredChannelRule(message="regional chargeback reservation needs this field"), RegionalChargebackReservationPhoneLengthRule(max_length=3600), RegionalChargebackReservationCodePrefixRule(prefix="X"), RegionalChargebackReservationSampleRateRangeRule(min=4.5, max=2222.8), RegionalChargebackReservationRequiredPhoneRule(message="regional chargeback reservation needs a value")],
    )


class RegionalChargebackReservationStore(Protocol):
    """Keeps regional chargeback reservations by code."""

    def find(self, code: str) -> RegionalChargebackReservation | None: ...

    def save(self, item: RegionalChargebackReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalChargebackReservation]: ...


@dataclass
class MemoryRegionalChargebackReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalChargebackReservation]
    order: list[str]

    def find(self, code: str) -> RegionalChargebackReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalChargebackReservation) -> None:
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

    def list(self) -> list[RegionalChargebackReservation]:
        out: list[RegionalChargebackReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_chargeback_reservation_store() -> RegionalChargebackReservationStore:
    return MemoryRegionalChargebackReservationStore(items={}, order=[])


@dataclass
class CachedRegionalChargebackReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalChargebackReservationStore
    entries: dict[str, RegionalChargebackReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalChargebackReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalChargebackReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalChargebackReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalChargebackReservation]:
        return self.inner.list()


def new_cached_regional_chargeback_reservation_store(
    inner: MemoryRegionalChargebackReservationStore,
    ttl: int,
    clock: Clock,
) -> RegionalChargebackReservationStore:
    return CachedRegionalChargebackReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalChargebackReservationQuery:
    """Selects regional chargeback reservations. Empty fields match all."""

    channel: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalChargebackReservation) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalChargebackReservation]) -> list[RegionalChargebackReservation]:
        matched: list[RegionalChargebackReservation] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_chargeback_reservations(
    store: RegionalChargebackReservationStore,
    query: RegionalChargebackReservationQuery,
) -> list[RegionalChargebackReservation]:
    return query.apply(store.list())


class RegionalChargebackReservationModifier(Protocol):
    """One step of the regional chargeback reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalChargebackReservation, value: float) -> float: ...


@dataclass
class PercentRegionalChargebackReservationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalChargebackReservation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRegionalChargebackReservationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalChargebackReservation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RegionalChargebackReservationCeilingOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ceiling times {self.weight}"

    def adjust(self, item: RegionalChargebackReservation, value: float) -> float:
        return value + item.ceiling * self.weight


@dataclass
class RegionalChargebackReservationEngine:
    """Runs the regional chargeback reservation steps in order and keeps a trace of each."""

    steps: list[RegionalChargebackReservationModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RegionalChargebackReservation) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalChargebackReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_regional_chargeback_reservation_engine() -> RegionalChargebackReservationEngine:
    return RegionalChargebackReservationEngine(
        steps=[PercentRegionalChargebackReservationAdjuster(percent=-5.6), RoundingRegionalChargebackReservationAdjuster(step=5.0), RegionalChargebackReservationCeilingOffsetAdjuster(weight=1.53)],
        trace=[],
        floor=0.4,
        ceiling=79416.6,
    )


@dataclass
class RegionalChargebackReservationView:
    """How screens and exports show a regional chargeback reservation."""

    code: str
    title: str
    channel: str
    sample_rate_text: str
    phone: str
    visible_text: str
    ceiling: str
    currency_text: str
    approved_text: str
    status_label: str


def to_regional_chargeback_reservation_view(
    item: RegionalChargebackReservation,
) -> RegionalChargebackReservationView:
    return RegionalChargebackReservationView(
        code=item.code,
        title=item.title,
        channel=item.channel,
        sample_rate_text=format(item.sample_rate, ".2f"),
        phone=item.phone,
        visible_text=f"{item.visible}",
        ceiling=format(item.ceiling, ".2f"),
        currency_text=item.currency,
        approved_text=f"{item.approved}",
        status_label=f"{item.status}".upper(),
    )


def to_regional_chargeback_reservation_views(
    items: list[RegionalChargebackReservation],
) -> list[RegionalChargebackReservationView]:
    views: list[RegionalChargebackReservationView] = []
    for item in items:
        views.append(to_regional_chargeback_reservation_view(item))
    return views


def sum_regional_chargeback_reservation_view(view: RegionalChargebackReservationView) -> float:
    parsed_sample_rate = float(view.sample_rate_text)
    parsed_ceiling = float(view.ceiling)
    return parsed_sample_rate + parsed_ceiling


@dataclass
class RegionalChargebackReservationDesk:
    """Moves regional chargeback reservations through their life cycle and keeps a journal of what it did."""

    store: RegionalChargebackReservationStore
    validator: RegionalChargebackReservationValidator
    clock: Clock
    journal: list[str]
    engine: RegionalChargebackReservationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional chargeback reservation {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalChargebackReservationStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional chargeback reservation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalChargebackReservationStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional chargeback reservation {code} not found")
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


def new_regional_chargeback_reservation_desk(
    store: RegionalChargebackReservationStore,
    clock: Clock,
) -> RegionalChargebackReservationDesk:
    return RegionalChargebackReservationDesk(
        store=store,
        validator=default_regional_chargeback_reservation_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_chargeback_reservation_engine(),
    )


def regional_chargeback_reservation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 58818.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 58818.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_regional_chargeback_reservation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def regional_chargeback_reservation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.44
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
