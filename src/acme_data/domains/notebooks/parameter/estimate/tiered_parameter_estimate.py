"""Tiered parameter estimates: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredParameterEstimateStatus(StrEnum):
    """Where a tiered parameter estimate is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class TieredParameterEstimate:
    """A tiered parameter estimate as the parameter team keeps it."""

    code: str
    label: str
    schema_version: int
    owner_id: str
    phone: str
    owner_team: str
    status: TieredParameterEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredParameterEstimateStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: TieredParameterEstimateStatus) -> bool:
        match self.status:
            case TieredParameterEstimateStatus.DRAFT:
                match next_:
                    case TieredParameterEstimateStatus.ACTIVE:
                        return True
                return False
            case TieredParameterEstimateStatus.PENDING:
                return next_ == TieredParameterEstimateStatus.CLOSED
            case TieredParameterEstimateStatus.ACTIVE:
                match next_:
                    case TieredParameterEstimateStatus.SUSPENDED | TieredParameterEstimateStatus.CLOSED:
                        return True
                return False
            case TieredParameterEstimateStatus.SUSPENDED:
                return next_ == TieredParameterEstimateStatus.CLOSED
        return False

    def move_to(self, next_: TieredParameterEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered parameter estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def measured_value(self) -> float:
        return float(self.schema_version)

    def copy(self) -> TieredParameterEstimate:
        return TieredParameterEstimate(
            code=self.code,
            label=self.label,
            schema_version=self.schema_version,
            owner_id=self.owner_id,
            phone=self.phone,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_tiered_parameter_estimate(code: str, label: str) -> TieredParameterEstimate:
    """Starts a tiered parameter estimate in status draft."""
    return TieredParameterEstimate(
        code=code,
        label=label,
        schema_version=0,
        owner_id="",
        phone="",
        owner_team="",
        status=TieredParameterEstimateStatus.DRAFT,
    )


class TieredParameterEstimateRule(Protocol):
    """A rule a tiered parameter estimate must pass. Check returns its problems, or none."""

    def check(self, item: TieredParameterEstimate) -> list[str]: ...


@dataclass
class TieredParameterEstimateRequiredCodeRule:
    message: str

    def check(self, item: TieredParameterEstimate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredParameterEstimateLabelLengthRule:
    max_length: int

    def check(self, item: TieredParameterEstimate) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredParameterEstimateRequiredPhoneRule:
    message: str

    def check(self, item: TieredParameterEstimate) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredParameterEstimatePhoneLengthRule:
    max_length: int

    def check(self, item: TieredParameterEstimate) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredParameterEstimateValidator:
    """Runs every rule of a tiered parameter estimate."""

    rules: list[TieredParameterEstimateRule]

    def validate(self, item: TieredParameterEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredParameterEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredParameterEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_parameter_estimate_validator() -> TieredParameterEstimateValidator:
    return TieredParameterEstimateValidator(
        rules=[TieredParameterEstimateRequiredCodeRule(message="tiered parameter estimate needs a value"), TieredParameterEstimateLabelLengthRule(max_length=1000), TieredParameterEstimateRequiredPhoneRule(message="tiered parameter estimate needs an entry"), TieredParameterEstimatePhoneLengthRule(max_length=255)],
    )


class TieredParameterEstimateStore(Protocol):
    """Keeps tiered parameter estimates by code."""

    def find(self, code: str) -> TieredParameterEstimate | None: ...

    def save(self, item: TieredParameterEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredParameterEstimate]: ...


@dataclass
class MemoryTieredParameterEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredParameterEstimate]
    order: list[str]

    def find(self, code: str) -> TieredParameterEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredParameterEstimate) -> None:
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

    def list(self) -> list[TieredParameterEstimate]:
        out: list[TieredParameterEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_parameter_estimate_store() -> TieredParameterEstimateStore:
    return MemoryTieredParameterEstimateStore(items={}, order=[])


@dataclass
class CachedTieredParameterEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredParameterEstimateStore
    entries: dict[str, TieredParameterEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredParameterEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredParameterEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredParameterEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredParameterEstimate]:
        return self.inner.list()


def new_cached_tiered_parameter_estimate_store(
    inner: MemoryTieredParameterEstimateStore,
    ttl: int,
    clock: Clock,
) -> TieredParameterEstimateStore:
    return CachedTieredParameterEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredParameterEstimateQuery:
    """Selects tiered parameter estimates. Empty fields match all."""

    owner_team: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredParameterEstimate) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredParameterEstimate]) -> list[TieredParameterEstimate]:
        matched: list[TieredParameterEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_parameter_estimates(
    store: TieredParameterEstimateStore,
    query: TieredParameterEstimateQuery,
) -> list[TieredParameterEstimate]:
    return query.apply(store.list())


class TieredParameterEstimateAdjuster(Protocol):
    """One step of the tiered parameter estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredParameterEstimate, value: float) -> float: ...


@dataclass
class RoundingTieredParameterEstimateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredParameterEstimate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumTieredParameterEstimateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredParameterEstimate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredParameterEstimateSchemaVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus schema version times {self.weight}"

    def adjust(self, item: TieredParameterEstimate, value: float) -> float:
        return value + float(item.schema_version) * self.weight


@dataclass
class OwnerTeamTieredParameterEstimateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: TieredParameterEstimate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentTieredParameterEstimateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredParameterEstimate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredParameterEstimateEngine:
    """Runs the tiered parameter estimate steps in order and keeps a trace of each."""

    steps: list[TieredParameterEstimateAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TieredParameterEstimate) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[TieredParameterEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_tiered_parameter_estimate_engine() -> TieredParameterEstimateEngine:
    return TieredParameterEstimateEngine(
        steps=[RoundingTieredParameterEstimateAdjuster(step=0.1), MinimumTieredParameterEstimateAdjuster(minimum=37.9), TieredParameterEstimateSchemaVersionOffsetAdjuster(weight=0.25), OwnerTeamTieredParameterEstimateAdjuster(factors={"north": 0.7}), PercentTieredParameterEstimateAdjuster(percent=4.9)],
        trace=[],
        floor=2.1,
        ceiling=13821.6,
    )


@dataclass
class TieredParameterEstimateReport:
    """Totals of tiered parameter estimates by owner team."""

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


def build_tiered_parameter_estimate_report(
    title: str,
    items: list[TieredParameterEstimate],
    clock: Clock,
) -> TieredParameterEstimateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return TieredParameterEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TieredParameterEstimateDesk:
    """Moves tiered parameter estimates through their life cycle and keeps a journal of what it did."""

    store: TieredParameterEstimateStore
    validator: TieredParameterEstimateValidator
    clock: Clock
    journal: list[str]
    engine: TieredParameterEstimateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered parameter estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredParameterEstimateStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered parameter estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredParameterEstimateStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered parameter estimate {code} not found")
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


def new_tiered_parameter_estimate_desk(
    store: TieredParameterEstimateStore,
    clock: Clock,
) -> TieredParameterEstimateDesk:
    return TieredParameterEstimateDesk(
        store=store,
        validator=default_tiered_parameter_estimate_validator(),
        clock=clock,
        journal=[],
        engine=default_tiered_parameter_estimate_engine(),
    )


def tiered_parameter_estimate_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 46252.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 46252.0:
            break
        spent += amount
        accepted += 1
    return accepted


def tiered_parameter_estimate_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60
