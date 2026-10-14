"""Primary dimension assignments: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PrimaryDimensionAssignmentStatus(StrEnum):
    """Where a primary dimension assignment is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PrimaryDimensionAssignment:
    """A primary dimension assignment as the dimension team keeps it."""

    code: str
    name: str
    region: str
    contact_email: str
    feature_name: str
    quantity: int
    status: PrimaryDimensionAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryDimensionAssignmentStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PrimaryDimensionAssignmentStatus) -> bool:
        match self.status:
            case PrimaryDimensionAssignmentStatus.DRAFT:
                match next_:
                    case PrimaryDimensionAssignmentStatus.PENDING | PrimaryDimensionAssignmentStatus.ACTIVE:
                        return True
                return False
            case PrimaryDimensionAssignmentStatus.PENDING:
                match next_:
                    case PrimaryDimensionAssignmentStatus.CLOSED:
                        return True
                return False
            case PrimaryDimensionAssignmentStatus.ACTIVE:
                match next_:
                    case PrimaryDimensionAssignmentStatus.CLOSED:
                        return True
                return False
            case PrimaryDimensionAssignmentStatus.SUSPENDED:
                match next_:
                    case PrimaryDimensionAssignmentStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryDimensionAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary dimension assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> PrimaryDimensionAssignment:
        return PrimaryDimensionAssignment(
            code=self.code,
            name=self.name,
            region=self.region,
            contact_email=self.contact_email,
            feature_name=self.feature_name,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_primary_dimension_assignment(code: str, name: str) -> PrimaryDimensionAssignment:
    """Starts a primary dimension assignment in status draft."""
    return PrimaryDimensionAssignment(
        code=code,
        name=name,
        region="",
        contact_email="",
        feature_name="",
        quantity=0,
        status=PrimaryDimensionAssignmentStatus.DRAFT,
    )


class PrimaryDimensionAssignmentRule(Protocol):
    """A rule a primary dimension assignment must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryDimensionAssignment) -> list[str]: ...


@dataclass
class PrimaryDimensionAssignmentCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryDimensionAssignment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryDimensionAssignmentRequiredRegionRule:
    message: str

    def check(self, item: PrimaryDimensionAssignment) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryDimensionAssignmentAllowedContactEmailRule:
    allowed: list[str]

    def check(self, item: PrimaryDimensionAssignment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.contact_email) in self.allowed:
            return [f"contact email {item.contact_email} is too long"]
        return []


@dataclass
class PrimaryDimensionAssignmentCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryDimensionAssignment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryDimensionAssignmentRequiredCodeRule:
    message: str

    def check(self, item: PrimaryDimensionAssignment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryDimensionAssignmentContactEmailLengthRule:
    max_length: int

    def check(self, item: PrimaryDimensionAssignment) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryDimensionAssignmentValidator:
    """Runs every rule of a primary dimension assignment."""

    rules: list[PrimaryDimensionAssignmentRule]

    def validate(self, item: PrimaryDimensionAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryDimensionAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryDimensionAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_dimension_assignment_validator() -> PrimaryDimensionAssignmentValidator:
    return PrimaryDimensionAssignmentValidator(
        rules=[PrimaryDimensionAssignmentCodeLengthRule(max_length=32), PrimaryDimensionAssignmentRequiredRegionRule(message="primary dimension assignment needs an entry"), PrimaryDimensionAssignmentAllowedContactEmailRule(allowed=["strict", "weighted", "scheduled"]), PrimaryDimensionAssignmentCodePrefixRule(prefix="Q"), PrimaryDimensionAssignmentRequiredCodeRule(message="primary dimension assignment needs this field"), PrimaryDimensionAssignmentContactEmailLengthRule(max_length=86400)],
    )


class PrimaryDimensionAssignmentStore(Protocol):
    """Keeps primary dimension assignments by code."""

    def find(self, code: str) -> PrimaryDimensionAssignment | None: ...

    def save(self, item: PrimaryDimensionAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryDimensionAssignment]: ...


@dataclass
class MemoryPrimaryDimensionAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryDimensionAssignment]
    order: list[str]

    def find(self, code: str) -> PrimaryDimensionAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryDimensionAssignment) -> None:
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

    def list(self) -> list[PrimaryDimensionAssignment]:
        out: list[PrimaryDimensionAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_dimension_assignment_store() -> PrimaryDimensionAssignmentStore:
    return MemoryPrimaryDimensionAssignmentStore(items={}, order=[])


@dataclass
class CachedPrimaryDimensionAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryDimensionAssignmentStore
    entries: dict[str, PrimaryDimensionAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryDimensionAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryDimensionAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryDimensionAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryDimensionAssignment]:
        return self.inner.list()


def new_cached_primary_dimension_assignment_store(
    inner: MemoryPrimaryDimensionAssignmentStore,
    ttl: int,
    clock: Clock,
) -> PrimaryDimensionAssignmentStore:
    return CachedPrimaryDimensionAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryDimensionAssignmentQuery:
    """Selects primary dimension assignments. Empty fields match all."""

    region: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryDimensionAssignment) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryDimensionAssignment]) -> list[PrimaryDimensionAssignment]:
        matched: list[PrimaryDimensionAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_dimension_assignments(
    store: PrimaryDimensionAssignmentStore,
    query: PrimaryDimensionAssignmentQuery,
) -> list[PrimaryDimensionAssignment]:
    return query.apply(store.list())


class PrimaryDimensionAssignmentFactor(Protocol):
    """One step of the primary dimension assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryDimensionAssignment, value: float) -> float: ...


@dataclass
class TieredPrimaryDimensionAssignmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryDimensionAssignment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingPrimaryDimensionAssignmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryDimensionAssignment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapPrimaryDimensionAssignmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryDimensionAssignment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumPrimaryDimensionAssignmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryDimensionAssignment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PrimaryDimensionAssignmentEngine:
    """Runs the primary dimension assignment steps in order and keeps a trace of each."""

    steps: list[PrimaryDimensionAssignmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PrimaryDimensionAssignment) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryDimensionAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_primary_dimension_assignment_engine() -> PrimaryDimensionAssignmentEngine:
    return PrimaryDimensionAssignmentEngine(
        steps=[TieredPrimaryDimensionAssignmentAdjuster(bounds=[522.0, 639.0, 1055.0, 9990.0], rates=[0.82, 1.01, 0.85, 1.16]), RoundingPrimaryDimensionAssignmentAdjuster(step=0.05), CapPrimaryDimensionAssignmentAdjuster(cap=28396.0), MinimumPrimaryDimensionAssignmentAdjuster(minimum=40.9)],
        trace=[],
        floor=4.3,
        ceiling=90282.0,
    )


@dataclass
class PrimaryDimensionAssignmentView:
    """How screens and exports show a primary dimension assignment."""

    code_text: str
    name_text: str
    region: str
    contact_email: str
    feature_name: str
    quantity: str
    status_label: str


def to_primary_dimension_assignment_view(item: PrimaryDimensionAssignment) -> PrimaryDimensionAssignmentView:
    return PrimaryDimensionAssignmentView(
        code_text=truncate(item.code, 64),
        name_text=item.name,
        region=item.region,
        contact_email=item.contact_email,
        feature_name=item.feature_name,
        quantity=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_primary_dimension_assignment_views(
    items: list[PrimaryDimensionAssignment],
) -> list[PrimaryDimensionAssignmentView]:
    views: list[PrimaryDimensionAssignmentView] = []
    for item in items:
        views.append(to_primary_dimension_assignment_view(item))
    return views


def sum_primary_dimension_assignment_view(view: PrimaryDimensionAssignmentView) -> float:
    parsed_quantity = int(view.quantity)
    return float(parsed_quantity)


@dataclass
class PrimaryDimensionAssignmentReport:
    """Totals of primary dimension assignments by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_primary_dimension_assignment_report(
    title: str,
    items: list[PrimaryDimensionAssignment],
    clock: Clock,
) -> PrimaryDimensionAssignmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryDimensionAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimaryDimensionAssignmentManager:
    """Moves primary dimension assignments through their life cycle and keeps a journal of what it did."""

    store: PrimaryDimensionAssignmentStore
    validator: PrimaryDimensionAssignmentValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryDimensionAssignmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary dimension assignment {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryDimensionAssignmentStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary dimension assignment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryDimensionAssignmentStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary dimension assignment {code} not found")
        result = self.engine.evaluate(item)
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


def new_primary_dimension_assignment_manager(
    store: PrimaryDimensionAssignmentStore,
    clock: Clock,
) -> PrimaryDimensionAssignmentManager:
    return PrimaryDimensionAssignmentManager(
        store=store,
        validator=default_primary_dimension_assignment_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_dimension_assignment_engine(),
    )


def primary_dimension_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.85
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_primary_dimension_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-dimension-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_primary_dimension_assignment_code(code: str) -> str:
    """Puts a primary dimension assignment code in its canonical PDA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PDA-"):
        return clean
    return f"PDA-{clean.replace(' ', '-')}"
