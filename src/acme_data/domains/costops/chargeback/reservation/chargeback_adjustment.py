"""Chargeback adjustments: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ChargebackAdjustmentStatus(StrEnum):
    """Where a chargeback adjustment is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ChargebackAdjustment:
    """A chargeback adjustment. Its code is unique within a tenant."""

    code: str
    name: str
    country: str
    weight: float
    sequence: int
    status: ChargebackAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ChargebackAdjustmentStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ChargebackAdjustmentStatus) -> bool:
        match self.status:
            case ChargebackAdjustmentStatus.PROPOSED:
                match next_:
                    case ChargebackAdjustmentStatus.REJECTED | ChargebackAdjustmentStatus.WITHDRAWN:
                        return True
                return False
            case ChargebackAdjustmentStatus.APPROVED:
                return next_ == ChargebackAdjustmentStatus.REJECTED
            case ChargebackAdjustmentStatus.REJECTED:
                match next_:
                    case ChargebackAdjustmentStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ChargebackAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"chargeback adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def net_load(self) -> float:
        return round(self.weight * float(self.sequence), 2)

    def copy(self) -> ChargebackAdjustment:
        return ChargebackAdjustment(
            code=self.code,
            name=self.name,
            country=self.country,
            weight=self.weight,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_chargeback_adjustment(code: str, name: str) -> ChargebackAdjustment:
    """Starts a chargeback adjustment in status proposed."""
    return ChargebackAdjustment(
        code=code,
        name=name,
        country="",
        weight=0.0,
        sequence=0,
        status=ChargebackAdjustmentStatus.PROPOSED,
    )


class ChargebackAdjustmentRule(Protocol):
    """A rule a chargeback adjustment must pass. Check returns its problems, or none."""

    def check(self, item: ChargebackAdjustment) -> list[str]: ...


@dataclass
class ChargebackAdjustmentAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ChargebackAdjustment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is expired"]
        return []


@dataclass
class ChargebackAdjustmentCodeLengthRule:
    max_length: int

    def check(self, item: ChargebackAdjustment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ChargebackAdjustmentWeightRangeRule:
    min: float
    max: float

    def check(self, item: ChargebackAdjustment) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class ChargebackAdjustmentCountryLengthRule:
    max_length: int

    def check(self, item: ChargebackAdjustment) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ChargebackAdjustmentNameLengthRule:
    max_length: int

    def check(self, item: ChargebackAdjustment) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ChargebackAdjustmentRequiredNameRule:
    message: str

    def check(self, item: ChargebackAdjustment) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ChargebackAdjustmentValidator:
    """Runs every rule of a chargeback adjustment."""

    rules: list[ChargebackAdjustmentRule]

    def validate(self, item: ChargebackAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ChargebackAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ChargebackAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_chargeback_adjustment_validator() -> ChargebackAdjustmentValidator:
    return ChargebackAdjustmentValidator(
        rules=[ChargebackAdjustmentAllowedCodeRule(allowed=["batched", "seasonal"]), ChargebackAdjustmentCodeLengthRule(max_length=1000), ChargebackAdjustmentWeightRangeRule(min=0.9, max=2107.7), ChargebackAdjustmentCountryLengthRule(max_length=255), ChargebackAdjustmentNameLengthRule(max_length=255), ChargebackAdjustmentRequiredNameRule(message="chargeback adjustment needs this field")],
    )


class ChargebackAdjustmentStore(Protocol):
    """Keeps chargeback adjustments by code."""

    def find(self, code: str) -> ChargebackAdjustment | None: ...

    def save(self, item: ChargebackAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ChargebackAdjustment]: ...


@dataclass
class MemoryChargebackAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ChargebackAdjustment]
    order: list[str]

    def find(self, code: str) -> ChargebackAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ChargebackAdjustment) -> None:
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

    def list(self) -> list[ChargebackAdjustment]:
        out: list[ChargebackAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_chargeback_adjustment_store() -> ChargebackAdjustmentStore:
    return MemoryChargebackAdjustmentStore(items={}, order=[])


@dataclass
class CachedChargebackAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryChargebackAdjustmentStore
    entries: dict[str, ChargebackAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ChargebackAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ChargebackAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ChargebackAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ChargebackAdjustment]:
        return self.inner.list()


def new_cached_chargeback_adjustment_store(
    inner: MemoryChargebackAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> ChargebackAdjustmentStore:
    return CachedChargebackAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ChargebackAdjustmentQuery:
    """Selects chargeback adjustments. Empty fields match all."""

    country: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: ChargebackAdjustment) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ChargebackAdjustment]) -> list[ChargebackAdjustment]:
        matched: list[ChargebackAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_chargeback_adjustments(
    store: ChargebackAdjustmentStore,
    query: ChargebackAdjustmentQuery,
) -> list[ChargebackAdjustment]:
    return query.apply(store.list())


class ChargebackAdjustmentStep(Protocol):
    """One step of the chargeback adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ChargebackAdjustment, value: float) -> float: ...


@dataclass
class MinimumChargebackAdjustmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ChargebackAdjustment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ChargebackAdjustmentSequenceOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sequence times {self.weight}"

    def adjust(self, item: ChargebackAdjustment, value: float) -> float:
        return value + float(item.sequence) * self.weight


@dataclass
class TieredChargebackAdjustmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ChargebackAdjustment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ChargebackAdjustmentEngine:
    """Runs the chargeback adjustment steps in order and keeps a trace of each."""

    steps: list[ChargebackAdjustmentStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ChargebackAdjustment) -> float:
        current = item.net_load()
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

    def evaluate_all(self, items: list[ChargebackAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_chargeback_adjustment_engine() -> ChargebackAdjustmentEngine:
    return ChargebackAdjustmentEngine(
        steps=[MinimumChargebackAdjustmentAdjuster(minimum=29.7), ChargebackAdjustmentSequenceOffsetAdjuster(weight=0.47), TieredChargebackAdjustmentAdjuster(bounds=[5134.0, 6904.0], rates=[0.99, 0.87])],
        trace=[],
        floor=1.2,
        ceiling=17490.0,
    )


@dataclass
class ChargebackAdjustmentView:
    """How screens and exports show a chargeback adjustment."""

    code: str
    name_text: str
    country_text: str
    weight: str
    sequence: str
    status_label: str


def to_chargeback_adjustment_view(item: ChargebackAdjustment) -> ChargebackAdjustmentView:
    return ChargebackAdjustmentView(
        code=item.code,
        name_text=truncate(item.name, 80),
        country_text=item.country,
        weight=format(item.weight, ".2f"),
        sequence=str(item.sequence),
        status_label=f"{item.status}".upper(),
    )


def to_chargeback_adjustment_views(items: list[ChargebackAdjustment]) -> list[ChargebackAdjustmentView]:
    views: list[ChargebackAdjustmentView] = []
    for item in items:
        views.append(to_chargeback_adjustment_view(item))
    return views


def sum_chargeback_adjustment_view(view: ChargebackAdjustmentView) -> float:
    parsed_weight = float(view.weight)
    parsed_sequence = int(view.sequence)
    return parsed_weight + float(parsed_sequence)


@dataclass
class ChargebackAdjustmentReport:
    """Totals of chargeback adjustments by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_chargeback_adjustment_report(
    title: str,
    items: list[ChargebackAdjustment],
    clock: Clock,
) -> ChargebackAdjustmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_load()
        counts[key] = counts.get(key, 0) + 1
    return ChargebackAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_chargeback_adjustment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("chargeback-adjustment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def chargeback_adjustment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 86370.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 86370.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_chargeback_adjustment_code(code: str) -> str:
    """Puts a chargeback adjustment code in its canonical CA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CA-"):
        return clean
    return f"CA-{clean.replace(' ', '-')}"
