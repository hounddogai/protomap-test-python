"""Primary guardrail assignments: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryGuardrailAssignmentStatus(StrEnum):
    """Where a primary guardrail assignment is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PrimaryGuardrailAssignment:
    """A primary guardrail assignment as the guardrail team keeps it."""

    code: str
    title: str
    category: str
    checksum: str
    attempts: int
    owner_id: str
    minimum: float
    amount: float
    quantity: int
    name: str
    external_ref: str
    status: PrimaryGuardrailAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryGuardrailAssignmentStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PrimaryGuardrailAssignmentStatus) -> bool:
        match self.status:
            case PrimaryGuardrailAssignmentStatus.DRAFT:
                match next_:
                    case PrimaryGuardrailAssignmentStatus.SUSPENDED | PrimaryGuardrailAssignmentStatus.CLOSED:
                        return True
                return False
            case PrimaryGuardrailAssignmentStatus.PENDING:
                match next_:
                    case PrimaryGuardrailAssignmentStatus.ACTIVE | PrimaryGuardrailAssignmentStatus.CLOSED:
                        return True
                return False
            case PrimaryGuardrailAssignmentStatus.ACTIVE:
                match next_:
                    case PrimaryGuardrailAssignmentStatus.CLOSED:
                        return True
                return False
            case PrimaryGuardrailAssignmentStatus.SUSPENDED:
                return next_ == PrimaryGuardrailAssignmentStatus.CLOSED
        return False

    def move_to(self, next_: PrimaryGuardrailAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary guardrail assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_exposure(self) -> float:
        return round(float(self.quantity) * self.amount, 2)

    def copy(self) -> PrimaryGuardrailAssignment:
        return PrimaryGuardrailAssignment(
            code=self.code,
            title=self.title,
            category=self.category,
            checksum=self.checksum,
            attempts=self.attempts,
            owner_id=self.owner_id,
            minimum=self.minimum,
            amount=self.amount,
            quantity=self.quantity,
            name=self.name,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_primary_guardrail_assignment(code: str, title: str) -> PrimaryGuardrailAssignment:
    """Starts a primary guardrail assignment in status draft."""
    return PrimaryGuardrailAssignment(
        code=code,
        title=title,
        category="",
        checksum="",
        attempts=0,
        owner_id="",
        minimum=0.0,
        amount=0.0,
        quantity=0,
        name="",
        external_ref="",
        status=PrimaryGuardrailAssignmentStatus.DRAFT,
    )


class PrimaryGuardrailAssignmentRule(Protocol):
    """A rule a primary guardrail assignment must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryGuardrailAssignment) -> list[str]: ...


@dataclass
class PrimaryGuardrailAssignmentChecksumLengthRule:
    max_length: int

    def check(self, item: PrimaryGuardrailAssignment) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryGuardrailAssignmentAmountRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryGuardrailAssignment) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryGuardrailAssignmentRequiredChecksumRule:
    message: str

    def check(self, item: PrimaryGuardrailAssignment) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryGuardrailAssignmentValidator:
    """Runs every rule of a primary guardrail assignment."""

    rules: list[PrimaryGuardrailAssignmentRule]

    def validate(self, item: PrimaryGuardrailAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryGuardrailAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryGuardrailAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_guardrail_assignment_validator() -> PrimaryGuardrailAssignmentValidator:
    return PrimaryGuardrailAssignmentValidator(
        rules=[PrimaryGuardrailAssignmentChecksumLengthRule(max_length=16), PrimaryGuardrailAssignmentAmountRangeRule(min=8.9, max=1584.5), PrimaryGuardrailAssignmentRequiredChecksumRule(message="primary guardrail assignment needs this field")],
    )


class PrimaryGuardrailAssignmentStore(Protocol):
    """Keeps primary guardrail assignments by code."""

    def find(self, code: str) -> PrimaryGuardrailAssignment | None: ...

    def save(self, item: PrimaryGuardrailAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryGuardrailAssignment]: ...


@dataclass
class MemoryPrimaryGuardrailAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryGuardrailAssignment]
    order: list[str]

    def find(self, code: str) -> PrimaryGuardrailAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryGuardrailAssignment) -> None:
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

    def list(self) -> list[PrimaryGuardrailAssignment]:
        out: list[PrimaryGuardrailAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_guardrail_assignment_store() -> PrimaryGuardrailAssignmentStore:
    return MemoryPrimaryGuardrailAssignmentStore(items={}, order=[])


@dataclass
class CachedPrimaryGuardrailAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryGuardrailAssignmentStore
    entries: dict[str, PrimaryGuardrailAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryGuardrailAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryGuardrailAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryGuardrailAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryGuardrailAssignment]:
        return self.inner.list()


def new_cached_primary_guardrail_assignment_store(
    inner: MemoryPrimaryGuardrailAssignmentStore,
    ttl: int,
    clock: Clock,
) -> PrimaryGuardrailAssignmentStore:
    return CachedPrimaryGuardrailAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryGuardrailAssignmentQuery:
    """Selects primary guardrail assignments. Empty fields match all."""

    category: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryGuardrailAssignment) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryGuardrailAssignment]) -> list[PrimaryGuardrailAssignment]:
        matched: list[PrimaryGuardrailAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_guardrail_assignments(
    store: PrimaryGuardrailAssignmentStore,
    query: PrimaryGuardrailAssignmentQuery,
) -> list[PrimaryGuardrailAssignment]:
    return query.apply(store.list())


class PrimaryGuardrailAssignmentStep(Protocol):
    """One step of the primary guardrail assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryGuardrailAssignment, value: float) -> float: ...


@dataclass
class FlaggedPrimaryGuardrailAssignmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryGuardrailAssignment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredPrimaryGuardrailAssignmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryGuardrailAssignment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CategoryPrimaryGuardrailAssignmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: PrimaryGuardrailAssignment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingPrimaryGuardrailAssignmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryGuardrailAssignment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumPrimaryGuardrailAssignmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryGuardrailAssignment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PrimaryGuardrailAssignmentEngine:
    """Runs the primary guardrail assignment steps in order and keeps a trace of each."""

    steps: list[PrimaryGuardrailAssignmentStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PrimaryGuardrailAssignment) -> float:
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

    def evaluate_all(self, items: list[PrimaryGuardrailAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_primary_guardrail_assignment_engine(flags: Registry) -> PrimaryGuardrailAssignmentEngine:
    return PrimaryGuardrailAssignmentEngine(
        steps=[FlaggedPrimaryGuardrailAssignmentAdjuster(flags=flags, flag="primary-guardrail-assignment-adaptive", percent=3.7), TieredPrimaryGuardrailAssignmentAdjuster(bounds=[863.0, 1130.0], rates=[0.9, 0.96]), CategoryPrimaryGuardrailAssignmentAdjuster(factors={"east": 0.86, "central": 1.08, "north": 1.17}), RoundingPrimaryGuardrailAssignmentAdjuster(step=5.0), MinimumPrimaryGuardrailAssignmentAdjuster(minimum=24.0)],
        trace=[],
        floor=0.9,
        ceiling=62411.0,
    )


@dataclass
class PrimaryGuardrailAssignmentView:
    """How screens and exports show a primary guardrail assignment."""

    code_text: str
    title: str
    category: str
    checksum: str
    attempts: str
    owner_id_text: str
    minimum: str
    amount_text: str
    quantity: str
    name: str
    external_ref: str
    status_label: str


def to_primary_guardrail_assignment_view(item: PrimaryGuardrailAssignment) -> PrimaryGuardrailAssignmentView:
    return PrimaryGuardrailAssignmentView(
        code_text=item.code,
        title=item.title,
        category=item.category,
        checksum=item.checksum,
        attempts=str(item.attempts),
        owner_id_text=item.owner_id,
        minimum=format(item.minimum, ".2f"),
        amount_text=format(item.amount, ".2f"),
        quantity=str(item.quantity),
        name=item.name,
        external_ref=item.external_ref,
        status_label=f"{item.status}".upper(),
    )


def to_primary_guardrail_assignment_views(
    items: list[PrimaryGuardrailAssignment],
) -> list[PrimaryGuardrailAssignmentView]:
    views: list[PrimaryGuardrailAssignmentView] = []
    for item in items:
        views.append(to_primary_guardrail_assignment_view(item))
    return views


def sum_primary_guardrail_assignment_view(view: PrimaryGuardrailAssignmentView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_minimum = float(view.minimum)
    parsed_amount = float(view.amount_text)
    return float(parsed_attempts) + parsed_minimum + parsed_amount


@dataclass
class PrimaryGuardrailAssignmentReport:
    """Totals of primary guardrail assignments by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_primary_guardrail_assignment_report(
    title: str,
    items: list[PrimaryGuardrailAssignment],
    clock: Clock,
) -> PrimaryGuardrailAssignmentReport:
    groups: dict[str, list[PrimaryGuardrailAssignment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryGuardrailAssignment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_exposure()), 2)
        counts[key] = len(members)
    return PrimaryGuardrailAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimaryGuardrailAssignmentService:
    """Moves primary guardrail assignments through their life cycle and keeps a journal of what it did."""

    store: PrimaryGuardrailAssignmentStore
    validator: PrimaryGuardrailAssignmentValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryGuardrailAssignmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary guardrail assignment {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryGuardrailAssignmentStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary guardrail assignment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryGuardrailAssignmentStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary guardrail assignment {code} not found")
        result = self.engine.evaluate(item)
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


def new_primary_guardrail_assignment_service(
    store: PrimaryGuardrailAssignmentStore,
    clock: Clock,
    flags: Registry,
) -> PrimaryGuardrailAssignmentService:
    return PrimaryGuardrailAssignmentService(
        store=store,
        validator=default_primary_guardrail_assignment_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_guardrail_assignment_engine(flags),
    )


def primary_guardrail_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.23
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_primary_guardrail_assignment(score: float) -> str:
    """Names the band a primary guardrail assignment score falls in."""
    if score < 57.5:
        return "medium"
    if score < 98.6:
        return "minimal"
    return "ok"


def probe_primary_guardrail_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-guardrail-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def primary_guardrail_assignment_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
