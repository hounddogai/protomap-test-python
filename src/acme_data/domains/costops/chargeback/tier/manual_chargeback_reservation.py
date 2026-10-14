"""Manual chargeback reservations: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualChargebackReservationStatus(StrEnum):
    """Where a manual chargeback reservation is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ManualChargebackReservation:
    """One manual chargeback reservation, with what the planners need to act on it."""

    code: str
    name: str
    sample_rate: float
    created_at: int
    discount: float
    status: ManualChargebackReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualChargebackReservationStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ManualChargebackReservationStatus) -> bool:
        match self.status:
            case ManualChargebackReservationStatus.OPEN:
                match next_:
                    case ManualChargebackReservationStatus.REOPENED:
                        return True
                return False
            case ManualChargebackReservationStatus.IN_REVIEW:
                return next_ == ManualChargebackReservationStatus.ARCHIVED
            case ManualChargebackReservationStatus.RESOLVED:
                return next_ == ManualChargebackReservationStatus.REOPENED or next_ == ManualChargebackReservationStatus.ARCHIVED
            case ManualChargebackReservationStatus.REOPENED:
                match next_:
                    case ManualChargebackReservationStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualChargebackReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual chargeback reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'manual chargeback reservation'} {self.code}"

    def projected_volume(self) -> float:
        return round(self.discount + float(self.created_at), 2)

    def copy(self) -> ManualChargebackReservation:
        return ManualChargebackReservation(
            code=self.code,
            name=self.name,
            sample_rate=self.sample_rate,
            created_at=self.created_at,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_manual_chargeback_reservation(code: str, name: str) -> ManualChargebackReservation:
    """Starts a manual chargeback reservation in status open."""
    return ManualChargebackReservation(
        code=code,
        name=name,
        sample_rate=0.0,
        created_at=0,
        discount=0.0,
        status=ManualChargebackReservationStatus.OPEN,
    )


class ManualChargebackReservationRule(Protocol):
    """A rule a manual chargeback reservation must pass. Check returns its problems, or none."""

    def check(self, item: ManualChargebackReservation) -> list[str]: ...


@dataclass
class ManualChargebackReservationRequiredNameRule:
    message: str

    def check(self, item: ManualChargebackReservation) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualChargebackReservationCodeLengthRule:
    max_length: int

    def check(self, item: ManualChargebackReservation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualChargebackReservationRequiredCodeRule:
    message: str

    def check(self, item: ManualChargebackReservation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualChargebackReservationCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: ManualChargebackReservation) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class ManualChargebackReservationDiscountRangeRule:
    min: float
    max: float

    def check(self, item: ManualChargebackReservation) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class ManualChargebackReservationValidator:
    """Runs every rule of a manual chargeback reservation."""

    rules: list[ManualChargebackReservationRule]

    def validate(self, item: ManualChargebackReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualChargebackReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualChargebackReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_chargeback_reservation_validator() -> ManualChargebackReservationValidator:
    return ManualChargebackReservationValidator(
        rules=[ManualChargebackReservationRequiredNameRule(message="manual chargeback reservation needs this field"), ManualChargebackReservationCodeLengthRule(max_length=32), ManualChargebackReservationRequiredCodeRule(message="manual chargeback reservation needs this field"), ManualChargebackReservationCreatedAtRangeRule(min=1000, max=3600), ManualChargebackReservationDiscountRangeRule(min=1.8, max=2592.9)],
    )


class ManualChargebackReservationStore(Protocol):
    """Keeps manual chargeback reservations by code."""

    def find(self, code: str) -> ManualChargebackReservation | None: ...

    def save(self, item: ManualChargebackReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualChargebackReservation]: ...


@dataclass
class MemoryManualChargebackReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualChargebackReservation]
    order: list[str]

    def find(self, code: str) -> ManualChargebackReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualChargebackReservation) -> None:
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

    def list(self) -> list[ManualChargebackReservation]:
        out: list[ManualChargebackReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_chargeback_reservation_store() -> ManualChargebackReservationStore:
    return MemoryManualChargebackReservationStore(items={}, order=[])


@dataclass
class CachedManualChargebackReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualChargebackReservationStore
    entries: dict[str, ManualChargebackReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualChargebackReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualChargebackReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualChargebackReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualChargebackReservation]:
        return self.inner.list()


def new_cached_manual_chargeback_reservation_store(
    inner: MemoryManualChargebackReservationStore,
    ttl: int,
    clock: Clock,
) -> ManualChargebackReservationStore:
    return CachedManualChargebackReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualChargebackReservationQuery:
    """Selects manual chargeback reservations. Empty fields match all."""

    name: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualChargebackReservation) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualChargebackReservation]) -> list[ManualChargebackReservation]:
        matched: list[ManualChargebackReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_chargeback_reservations(
    store: ManualChargebackReservationStore,
    query: ManualChargebackReservationQuery,
) -> list[ManualChargebackReservation]:
    return query.apply(store.list())


class ManualChargebackReservationModifier(Protocol):
    """One step of the manual chargeback reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualChargebackReservation, value: float) -> float: ...


@dataclass
class PercentManualChargebackReservationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualChargebackReservation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumManualChargebackReservationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualChargebackReservation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredManualChargebackReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualChargebackReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class NameManualChargebackReservationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ManualChargebackReservation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedManualChargebackReservationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualChargebackReservation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualChargebackReservationEngine:
    """Runs the manual chargeback reservation steps in order and keeps a trace of each."""

    steps: list[ManualChargebackReservationModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ManualChargebackReservation) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[ManualChargebackReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_manual_chargeback_reservation_engine(flags: Registry) -> ManualChargebackReservationEngine:
    return ManualChargebackReservationEngine(
        steps=[PercentManualChargebackReservationAdjuster(percent=10.6), MinimumManualChargebackReservationAdjuster(minimum=38.8), TieredManualChargebackReservationAdjuster(bounds=[1942.0, 7647.0, 8960.0], rates=[0.81, 1.16, 0.92]), NameManualChargebackReservationAdjuster(factors={"south": 0.94, "online": 0.89}), FlaggedManualChargebackReservationAdjuster(flags=flags, flag="manual-chargeback-reservation-pending", percent=-0.3)],
        trace=[],
        floor=2.5,
        ceiling=59617.6,
    )


@dataclass
class ManualChargebackReservationView:
    """How screens and exports show a manual chargeback reservation."""

    code_text: str
    name_text: str
    sample_rate: str
    created_at: str
    discount: str
    status_label: str


def to_manual_chargeback_reservation_view(item: ManualChargebackReservation) -> ManualChargebackReservationView:
    return ManualChargebackReservationView(
        code_text=item.code,
        name_text=item.name,
        sample_rate=format(item.sample_rate, ".2f"),
        created_at=str(item.created_at),
        discount=format(item.discount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_manual_chargeback_reservation_views(
    items: list[ManualChargebackReservation],
) -> list[ManualChargebackReservationView]:
    views: list[ManualChargebackReservationView] = []
    for item in items:
        views.append(to_manual_chargeback_reservation_view(item))
    return views


def sum_manual_chargeback_reservation_view(view: ManualChargebackReservationView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    parsed_created_at = int(view.created_at)
    parsed_discount = float(view.discount)
    return parsed_sample_rate + float(parsed_created_at) + parsed_discount


@dataclass
class ManualChargebackReservationReport:
    """Totals of manual chargeback reservations by name."""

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


def build_manual_chargeback_reservation_report(
    title: str,
    items: list[ManualChargebackReservation],
    clock: Clock,
) -> ManualChargebackReservationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return ManualChargebackReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualChargebackReservationManager:
    """Moves manual chargeback reservations through their life cycle and keeps a journal of what it did."""

    store: ManualChargebackReservationStore
    validator: ManualChargebackReservationValidator
    clock: Clock
    journal: list[str]
    engine: ManualChargebackReservationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual chargeback reservation {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualChargebackReservationStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual chargeback reservation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualChargebackReservationStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual chargeback reservation {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_manual_chargeback_reservation_manager(
    store: ManualChargebackReservationStore,
    clock: Clock,
    flags: Registry,
) -> ManualChargebackReservationManager:
    return ManualChargebackReservationManager(
        store=store,
        validator=default_manual_chargeback_reservation_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_chargeback_reservation_engine(flags),
    )


def classify_manual_chargeback_reservation(score: float) -> str:
    """Names the band a manual chargeback reservation score falls in."""
    if score < 7.2:
        return "minimal"
    if score < 62.2:
        return "low"
    if score < 66.0:
        return "watch"
    return "ok"


def merge_manual_chargeback_reservation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
