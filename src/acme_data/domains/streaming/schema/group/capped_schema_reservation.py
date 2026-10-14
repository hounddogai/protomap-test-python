"""Capped schema reservations: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CappedSchemaReservationStatus(StrEnum):
    """Where a capped schema reservation is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class CappedSchemaReservation:
    """A capped schema reservation. Its code is unique within a tenant."""

    code: str
    name: str
    timezone: str
    label: str
    sample_rate: float
    cost: float
    version: int
    job_id: str
    accuracy: float
    owner_team: str
    row_count: int
    status: CappedSchemaReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedSchemaReservationStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: CappedSchemaReservationStatus) -> bool:
        match self.status:
            case CappedSchemaReservationStatus.OPEN:
                match next_:
                    case CappedSchemaReservationStatus.RESOLVED:
                        return True
                return False
            case CappedSchemaReservationStatus.IN_REVIEW:
                return next_ == CappedSchemaReservationStatus.REOPENED
            case CappedSchemaReservationStatus.RESOLVED:
                match next_:
                    case CappedSchemaReservationStatus.REOPENED | CappedSchemaReservationStatus.ARCHIVED:
                        return True
                return False
            case CappedSchemaReservationStatus.REOPENED:
                match next_:
                    case CappedSchemaReservationStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedSchemaReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped schema reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_volume(self) -> float:
        return round(self.sample_rate + float(self.row_count), 2)

    def copy(self) -> CappedSchemaReservation:
        return CappedSchemaReservation(
            code=self.code,
            name=self.name,
            timezone=self.timezone,
            label=self.label,
            sample_rate=self.sample_rate,
            cost=self.cost,
            version=self.version,
            job_id=self.job_id,
            accuracy=self.accuracy,
            owner_team=self.owner_team,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_capped_schema_reservation(code: str, name: str) -> CappedSchemaReservation:
    """Starts a capped schema reservation in status open."""
    return CappedSchemaReservation(
        code=code,
        name=name,
        timezone="",
        label="",
        sample_rate=0.0,
        cost=0.0,
        version=0,
        job_id="",
        accuracy=0.0,
        owner_team="",
        row_count=0,
        status=CappedSchemaReservationStatus.OPEN,
    )


class CappedSchemaReservationRule(Protocol):
    """A rule a capped schema reservation must pass. Check returns its problems, or none."""

    def check(self, item: CappedSchemaReservation) -> list[str]: ...


@dataclass
class CappedSchemaReservationRequiredNameRule:
    message: str

    def check(self, item: CappedSchemaReservation) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedSchemaReservationVersionRangeRule:
    min: int
    max: int

    def check(self, item: CappedSchemaReservation) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class CappedSchemaReservationNameLengthRule:
    max_length: int

    def check(self, item: CappedSchemaReservation) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedSchemaReservationCostRangeRule:
    min: float
    max: float

    def check(self, item: CappedSchemaReservation) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class CappedSchemaReservationAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: CappedSchemaReservation) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class CappedSchemaReservationAllowedJobIdRule:
    allowed: list[str]

    def check(self, item: CappedSchemaReservation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.job_id) in self.allowed:
            return [f"job id {item.job_id} is too long"]
        return []


@dataclass
class CappedSchemaReservationValidator:
    """Runs every rule of a capped schema reservation."""

    rules: list[CappedSchemaReservationRule]

    def validate(self, item: CappedSchemaReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedSchemaReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedSchemaReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_schema_reservation_validator() -> CappedSchemaReservationValidator:
    return CappedSchemaReservationValidator(
        rules=[CappedSchemaReservationRequiredNameRule(message="capped schema reservation needs an entry"), CappedSchemaReservationVersionRangeRule(min=80, max=80), CappedSchemaReservationNameLengthRule(max_length=120), CappedSchemaReservationCostRangeRule(min=6.5, max=4627.7), CappedSchemaReservationAccuracyRangeRule(min=0.8, max=3482.3), CappedSchemaReservationAllowedJobIdRule(allowed=["rolling", "batched"])],
    )


class CappedSchemaReservationStore(Protocol):
    """Keeps capped schema reservations by code."""

    def find(self, code: str) -> CappedSchemaReservation | None: ...

    def save(self, item: CappedSchemaReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedSchemaReservation]: ...


@dataclass
class MemoryCappedSchemaReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedSchemaReservation]
    order: list[str]

    def find(self, code: str) -> CappedSchemaReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedSchemaReservation) -> None:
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

    def list(self) -> list[CappedSchemaReservation]:
        out: list[CappedSchemaReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_schema_reservation_store() -> CappedSchemaReservationStore:
    return MemoryCappedSchemaReservationStore(items={}, order=[])


@dataclass
class CachedCappedSchemaReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedSchemaReservationStore
    entries: dict[str, CappedSchemaReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedSchemaReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedSchemaReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedSchemaReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedSchemaReservation]:
        return self.inner.list()


def new_cached_capped_schema_reservation_store(
    inner: MemoryCappedSchemaReservationStore,
    ttl: int,
    clock: Clock,
) -> CappedSchemaReservationStore:
    return CachedCappedSchemaReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedSchemaReservationQuery:
    """Selects capped schema reservations. Empty fields match all."""

    owner_team: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedSchemaReservation) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedSchemaReservation]) -> list[CappedSchemaReservation]:
        matched: list[CappedSchemaReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_schema_reservations(
    store: CappedSchemaReservationStore,
    query: CappedSchemaReservationQuery,
) -> list[CappedSchemaReservation]:
    return query.apply(store.list())


class CappedSchemaReservationAdjuster(Protocol):
    """One step of the capped schema reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedSchemaReservation, value: float) -> float: ...


@dataclass
class TieredCappedSchemaReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedSchemaReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CappedSchemaReservationCostOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus cost times {self.weight}"

    def adjust(self, item: CappedSchemaReservation, value: float) -> float:
        return value + item.cost * self.weight


@dataclass
class PercentCappedSchemaReservationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedSchemaReservation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CappedSchemaReservationEngine:
    """Runs the capped schema reservation steps in order and keeps a trace of each."""

    steps: list[CappedSchemaReservationAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CappedSchemaReservation) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[CappedSchemaReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_capped_schema_reservation_engine() -> CappedSchemaReservationEngine:
    return CappedSchemaReservationEngine(
        steps=[TieredCappedSchemaReservationAdjuster(bounds=[1184.0, 8381.0, 8540.0], rates=[1.07, 0.82, 1.11]), CappedSchemaReservationCostOffsetAdjuster(weight=1.51), PercentCappedSchemaReservationAdjuster(percent=-19.6)],
        trace=[],
        floor=2.5,
        ceiling=27082.4,
    )


@dataclass
class CappedSchemaReservationView:
    """How screens and exports show a capped schema reservation."""

    code: str
    name: str
    timezone: str
    label: str
    sample_rate: str
    cost: str
    version: str
    job_id: str
    accuracy: str
    owner_team: str
    row_count_text: str
    status_label: str


def to_capped_schema_reservation_view(item: CappedSchemaReservation) -> CappedSchemaReservationView:
    return CappedSchemaReservationView(
        code=item.code,
        name=item.name,
        timezone=truncate(item.timezone, 80),
        label=truncate(item.label, 40),
        sample_rate=format(item.sample_rate, ".2f"),
        cost=format(item.cost, ".2f"),
        version=str(item.version),
        job_id=truncate(item.job_id, 64),
        accuracy=format(item.accuracy, ".2f"),
        owner_team=item.owner_team,
        row_count_text=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_capped_schema_reservation_views(items: list[CappedSchemaReservation]) -> list[CappedSchemaReservationView]:
    views: list[CappedSchemaReservationView] = []
    for item in items:
        views.append(to_capped_schema_reservation_view(item))
    return views


def sum_capped_schema_reservation_view(view: CappedSchemaReservationView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    parsed_cost = float(view.cost)
    parsed_version = int(view.version)
    return parsed_sample_rate + parsed_cost + float(parsed_version)


@dataclass
class CappedSchemaReservationReport:
    """Totals of capped schema reservations by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_capped_schema_reservation_report(
    title: str,
    items: list[CappedSchemaReservation],
    clock: Clock,
) -> CappedSchemaReservationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_volume()
        counts[key] = counts.get(key, 0) + 1
    return CappedSchemaReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CappedSchemaReservationService:
    """Moves capped schema reservations through their life cycle and keeps a journal of what it did."""

    store: CappedSchemaReservationStore
    validator: CappedSchemaReservationValidator
    clock: Clock
    journal: list[str]
    engine: CappedSchemaReservationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped schema reservation {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedSchemaReservationStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped schema reservation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedSchemaReservationStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped schema reservation {code} not found")
        result = self.engine.run(item)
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


def new_capped_schema_reservation_service(
    store: CappedSchemaReservationStore,
    clock: Clock,
) -> CappedSchemaReservationService:
    return CappedSchemaReservationService(
        store=store,
        validator=default_capped_schema_reservation_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_schema_reservation_engine(),
    )


def capped_schema_reservation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.77
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_capped_schema_reservation_code(code: str) -> str:
    """Puts a capped schema reservation code in its canonical CSR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CSR-"):
        return clean
    return f"CSR-{clean.replace(' ', '-')}"


def capped_schema_reservation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def merge_capped_schema_reservation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
