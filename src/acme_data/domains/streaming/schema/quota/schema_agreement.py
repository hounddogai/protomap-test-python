"""Schema agreements: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SchemaAgreementStatus(StrEnum):
    """Where a schema agreement is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class SchemaAgreement:
    """The record of a schema agreement and its current status."""

    code: str
    title: str
    owner_team: str
    minimum: float
    accuracy: float
    status: SchemaAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SchemaAgreementStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: SchemaAgreementStatus) -> bool:
        match self.status:
            case SchemaAgreementStatus.DRAFT:
                match next_:
                    case SchemaAgreementStatus.PENDING | SchemaAgreementStatus.CLOSED:
                        return True
                return False
            case SchemaAgreementStatus.PENDING:
                return next_ == SchemaAgreementStatus.CLOSED
            case SchemaAgreementStatus.ACTIVE:
                match next_:
                    case SchemaAgreementStatus.SUSPENDED | SchemaAgreementStatus.CLOSED:
                        return True
                return False
            case SchemaAgreementStatus.SUSPENDED:
                return next_ == SchemaAgreementStatus.CLOSED
        return False

    def move_to(self, next_: SchemaAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schema agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'schema agreement'} {self.code}"

    def projected_exposure(self) -> float:
        return round(self.accuracy + self.minimum, 2)

    def copy(self) -> SchemaAgreement:
        return SchemaAgreement(
            code=self.code,
            title=self.title,
            owner_team=self.owner_team,
            minimum=self.minimum,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_schema_agreement(code: str, title: str) -> SchemaAgreement:
    """Starts a schema agreement in status draft."""
    return SchemaAgreement(
        code=code,
        title=title,
        owner_team="",
        minimum=0.0,
        accuracy=0.0,
        status=SchemaAgreementStatus.DRAFT,
    )


class SchemaAgreementRule(Protocol):
    """A rule a schema agreement must pass. Check returns its problems, or none."""

    def check(self, item: SchemaAgreement) -> list[str]: ...


@dataclass
class SchemaAgreementTitleLengthRule:
    max_length: int

    def check(self, item: SchemaAgreement) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SchemaAgreementCodePrefixRule:
    prefix: str

    def check(self, item: SchemaAgreement) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SchemaAgreementRequiredCodeRule:
    message: str

    def check(self, item: SchemaAgreement) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SchemaAgreementValidator:
    """Runs every rule of a schema agreement."""

    rules: list[SchemaAgreementRule]

    def validate(self, item: SchemaAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SchemaAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SchemaAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schema_agreement_validator() -> SchemaAgreementValidator:
    return SchemaAgreementValidator(
        rules=[SchemaAgreementTitleLengthRule(max_length=80), SchemaAgreementCodePrefixRule(prefix="X"), SchemaAgreementRequiredCodeRule(message="schema agreement needs an entry")],
    )


class SchemaAgreementStore(Protocol):
    """Keeps schema agreements by code."""

    def find(self, code: str) -> SchemaAgreement | None: ...

    def save(self, item: SchemaAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SchemaAgreement]: ...


@dataclass
class MemorySchemaAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SchemaAgreement]
    order: list[str]

    def find(self, code: str) -> SchemaAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SchemaAgreement) -> None:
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

    def list(self) -> list[SchemaAgreement]:
        out: list[SchemaAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schema_agreement_store() -> SchemaAgreementStore:
    return MemorySchemaAgreementStore(items={}, order=[])


@dataclass
class CachedSchemaAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySchemaAgreementStore
    entries: dict[str, SchemaAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SchemaAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SchemaAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SchemaAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SchemaAgreement]:
        return self.inner.list()


def new_cached_schema_agreement_store(
    inner: MemorySchemaAgreementStore,
    ttl: int,
    clock: Clock,
) -> SchemaAgreementStore:
    return CachedSchemaAgreementStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SchemaAgreementQuery:
    """Selects schema agreements. Empty fields match all."""

    owner_team: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: SchemaAgreement) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SchemaAgreement]) -> list[SchemaAgreement]:
        matched: list[SchemaAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schema_agreements(store: SchemaAgreementStore, query: SchemaAgreementQuery) -> list[SchemaAgreement]:
    return query.apply(store.list())


class SchemaAgreementModifier(Protocol):
    """One step of the schema agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SchemaAgreement, value: float) -> float: ...


@dataclass
class MinimumSchemaAgreementAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SchemaAgreement, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SchemaAgreementAccuracyOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus accuracy times {self.weight}"

    def adjust(self, item: SchemaAgreement, value: float) -> float:
        return value + item.accuracy * self.weight


@dataclass
class CapSchemaAgreementAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SchemaAgreement, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingSchemaAgreementAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SchemaAgreement, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SchemaAgreementEngine:
    """Runs the schema agreement steps in order and keeps a trace of each."""

    steps: list[SchemaAgreementModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SchemaAgreement) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[SchemaAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_schema_agreement_engine() -> SchemaAgreementEngine:
    return SchemaAgreementEngine(
        steps=[MinimumSchemaAgreementAdjuster(minimum=14.8), SchemaAgreementAccuracyOffsetAdjuster(weight=0.46), CapSchemaAgreementAdjuster(cap=25986.0), RoundingSchemaAgreementAdjuster(step=0.05)],
        trace=[],
        floor=3.1,
        ceiling=40894.6,
    )


@dataclass
class SchemaAgreementView:
    """How screens and exports show a schema agreement."""

    code_text: str
    title: str
    owner_team: str
    minimum: str
    accuracy_text: str
    status_label: str


def to_schema_agreement_view(item: SchemaAgreement) -> SchemaAgreementView:
    return SchemaAgreementView(
        code_text=item.code,
        title=item.title,
        owner_team=truncate(item.owner_team, 64),
        minimum=format(item.minimum, ".2f"),
        accuracy_text=format(item.accuracy, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_schema_agreement_views(items: list[SchemaAgreement]) -> list[SchemaAgreementView]:
    views: list[SchemaAgreementView] = []
    for item in items:
        views.append(to_schema_agreement_view(item))
    return views


def sum_schema_agreement_view(view: SchemaAgreementView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_accuracy = float(view.accuracy_text)
    return parsed_minimum + parsed_accuracy


@dataclass
class SchemaAgreementReport:
    """Totals of schema agreements by owner team."""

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


def build_schema_agreement_report(title: str, items: list[SchemaAgreement], clock: Clock) -> SchemaAgreementReport:
    groups: dict[str, list[SchemaAgreement]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SchemaAgreement] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return SchemaAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_schema_agreement() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("schema-agreement")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def schema_agreement_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def normalize_schema_agreement_code(code: str) -> str:
    """Puts a schema agreement code in its canonical SA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SA-"):
        return clean
    return f"SA-{clean.replace(' ', '-')}"


def schema_agreement_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 9346.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 9346.0:
            break
        spent += amount
        accepted += 1
    return accepted
