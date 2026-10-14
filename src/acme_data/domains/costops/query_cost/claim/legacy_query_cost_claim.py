"""Legacy query cost claims: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyQueryCostClaimStatus(StrEnum):
    """Where a legacy query cost claim is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LegacyQueryCostClaim:
    """The record of a legacy query cost claim and its current status."""

    code: str
    name: str
    discount: float
    watermark: int
    unit: str
    maximum: float
    status: LegacyQueryCostClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyQueryCostClaimStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LegacyQueryCostClaimStatus) -> bool:
        match self.status:
            case LegacyQueryCostClaimStatus.NEW:
                match next_:
                    case LegacyQueryCostClaimStatus.FAILED:
                        return True
                return False
            case LegacyQueryCostClaimStatus.QUEUED:
                match next_:
                    case LegacyQueryCostClaimStatus.RUNNING | LegacyQueryCostClaimStatus.FAILED:
                        return True
                return False
            case LegacyQueryCostClaimStatus.RUNNING:
                match next_:
                    case LegacyQueryCostClaimStatus.DONE | LegacyQueryCostClaimStatus.FAILED:
                        return True
                return False
            case LegacyQueryCostClaimStatus.DONE:
                match next_:
                    case LegacyQueryCostClaimStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyQueryCostClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy query cost claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_total(self) -> float:
        return round(self.discount * float(self.watermark), 2)

    def copy(self) -> LegacyQueryCostClaim:
        return LegacyQueryCostClaim(
            code=self.code,
            name=self.name,
            discount=self.discount,
            watermark=self.watermark,
            unit=self.unit,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_legacy_query_cost_claim(code: str, name: str) -> LegacyQueryCostClaim:
    """Starts a legacy query cost claim in status new."""
    return LegacyQueryCostClaim(
        code=code,
        name=name,
        discount=0.0,
        watermark=0,
        unit="",
        maximum=0.0,
        status=LegacyQueryCostClaimStatus.NEW,
    )


class LegacyQueryCostClaimRule(Protocol):
    """A rule a legacy query cost claim must pass. Check returns its problems, or none."""

    def check(self, item: LegacyQueryCostClaim) -> list[str]: ...


@dataclass
class LegacyQueryCostClaimRequiredUnitRule:
    message: str

    def check(self, item: LegacyQueryCostClaim) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyQueryCostClaimUnitLengthRule:
    max_length: int

    def check(self, item: LegacyQueryCostClaim) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyQueryCostClaimCodeLengthRule:
    max_length: int

    def check(self, item: LegacyQueryCostClaim) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyQueryCostClaimCodePrefixRule:
    prefix: str

    def check(self, item: LegacyQueryCostClaim) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyQueryCostClaimRequiredNameRule:
    message: str

    def check(self, item: LegacyQueryCostClaim) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyQueryCostClaimNameLengthRule:
    max_length: int

    def check(self, item: LegacyQueryCostClaim) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyQueryCostClaimValidator:
    """Runs every rule of a legacy query cost claim."""

    rules: list[LegacyQueryCostClaimRule]

    def validate(self, item: LegacyQueryCostClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyQueryCostClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyQueryCostClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_query_cost_claim_validator() -> LegacyQueryCostClaimValidator:
    return LegacyQueryCostClaimValidator(
        rules=[LegacyQueryCostClaimRequiredUnitRule(message="legacy query cost claim needs an entry"), LegacyQueryCostClaimUnitLengthRule(max_length=120), LegacyQueryCostClaimCodeLengthRule(max_length=64), LegacyQueryCostClaimCodePrefixRule(prefix="X"), LegacyQueryCostClaimRequiredNameRule(message="legacy query cost claim needs this field"), LegacyQueryCostClaimNameLengthRule(max_length=120)],
    )


class LegacyQueryCostClaimStore(Protocol):
    """Keeps legacy query cost claims by code."""

    def find(self, code: str) -> LegacyQueryCostClaim | None: ...

    def save(self, item: LegacyQueryCostClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyQueryCostClaim]: ...


@dataclass
class MemoryLegacyQueryCostClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyQueryCostClaim]
    order: list[str]

    def find(self, code: str) -> LegacyQueryCostClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyQueryCostClaim) -> None:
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

    def list(self) -> list[LegacyQueryCostClaim]:
        out: list[LegacyQueryCostClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_query_cost_claim_store() -> LegacyQueryCostClaimStore:
    return MemoryLegacyQueryCostClaimStore(items={}, order=[])


@dataclass
class CachedLegacyQueryCostClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyQueryCostClaimStore
    entries: dict[str, LegacyQueryCostClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyQueryCostClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyQueryCostClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyQueryCostClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyQueryCostClaim]:
        return self.inner.list()


def new_cached_legacy_query_cost_claim_store(
    inner: MemoryLegacyQueryCostClaimStore,
    ttl: int,
    clock: Clock,
) -> LegacyQueryCostClaimStore:
    return CachedLegacyQueryCostClaimStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyQueryCostClaimQuery:
    """Selects legacy query cost claims. Empty fields match all."""

    unit: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyQueryCostClaim) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyQueryCostClaim]) -> list[LegacyQueryCostClaim]:
        matched: list[LegacyQueryCostClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_query_cost_claims(
    store: LegacyQueryCostClaimStore,
    query: LegacyQueryCostClaimQuery,
) -> list[LegacyQueryCostClaim]:
    return query.apply(store.list())


class LegacyQueryCostClaimFactor(Protocol):
    """One step of the legacy query cost claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyQueryCostClaim, value: float) -> float: ...


@dataclass
class TieredLegacyQueryCostClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyQueryCostClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingLegacyQueryCostClaimAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyQueryCostClaim, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentLegacyQueryCostClaimAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyQueryCostClaim, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumLegacyQueryCostClaimAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyQueryCostClaim, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapLegacyQueryCostClaimAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyQueryCostClaim, value: float) -> float:
        return min(value, self.cap)


@dataclass
class UnitLegacyQueryCostClaimAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: LegacyQueryCostClaim, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class LegacyQueryCostClaimEngine:
    """Runs the legacy query cost claim steps in order and keeps a trace of each."""

    steps: list[LegacyQueryCostClaimFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LegacyQueryCostClaim) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[LegacyQueryCostClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_legacy_query_cost_claim_engine() -> LegacyQueryCostClaimEngine:
    return LegacyQueryCostClaimEngine(
        steps=[TieredLegacyQueryCostClaimAdjuster(bounds=[1211.0, 3093.0, 5743.0, 9116.0], rates=[1.14, 1.07, 0.96, 1.12]), RoundingLegacyQueryCostClaimAdjuster(step=5.0), PercentLegacyQueryCostClaimAdjuster(percent=20.4), MinimumLegacyQueryCostClaimAdjuster(minimum=7.0), CapLegacyQueryCostClaimAdjuster(cap=10732.0), UnitLegacyQueryCostClaimAdjuster(factors={"east": 0.75, "west": 0.83, "south": 1.2})],
        trace=[],
        floor=4.7,
        ceiling=82490.5,
    )


@dataclass
class LegacyQueryCostClaimView:
    """How screens and exports show a legacy query cost claim."""

    code: str
    name: str
    discount: str
    watermark: str
    unit: str
    maximum: str
    status_label: str


def to_legacy_query_cost_claim_view(item: LegacyQueryCostClaim) -> LegacyQueryCostClaimView:
    return LegacyQueryCostClaimView(
        code=item.code,
        name=item.name,
        discount=format(item.discount, ".2f"),
        watermark=str(item.watermark),
        unit=item.unit,
        maximum=format(item.maximum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_query_cost_claim_views(items: list[LegacyQueryCostClaim]) -> list[LegacyQueryCostClaimView]:
    views: list[LegacyQueryCostClaimView] = []
    for item in items:
        views.append(to_legacy_query_cost_claim_view(item))
    return views


def sum_legacy_query_cost_claim_view(view: LegacyQueryCostClaimView) -> float:
    parsed_discount = float(view.discount)
    parsed_watermark = int(view.watermark)
    parsed_maximum = float(view.maximum)
    return parsed_discount + float(parsed_watermark) + parsed_maximum


@dataclass
class LegacyQueryCostClaimReport:
    """Totals of legacy query cost claims by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_legacy_query_cost_claim_report(
    title: str,
    items: list[LegacyQueryCostClaim],
    clock: Clock,
) -> LegacyQueryCostClaimReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return LegacyQueryCostClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LegacyQueryCostClaimCoordinator:
    """Moves legacy query cost claims through their life cycle and keeps a journal of what it did."""

    store: LegacyQueryCostClaimStore
    validator: LegacyQueryCostClaimValidator
    clock: Clock
    journal: list[str]
    engine: LegacyQueryCostClaimEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy query cost claim {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyQueryCostClaimStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy query cost claim {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyQueryCostClaimStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy query cost claim {code} not found")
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


def new_legacy_query_cost_claim_coordinator(
    store: LegacyQueryCostClaimStore,
    clock: Clock,
) -> LegacyQueryCostClaimCoordinator:
    return LegacyQueryCostClaimCoordinator(
        store=store,
        validator=default_legacy_query_cost_claim_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_query_cost_claim_engine(),
    )


def legacy_query_cost_claim_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def legacy_query_cost_claim_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.14
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_legacy_query_cost_claim(score: float) -> str:
    """Names the band a legacy query cost claim score falls in."""
    if score < 9.4:
        return "minimal"
    if score < 14.2:
        return "ok"
    return "high"


def legacy_query_cost_claim_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 73437.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 73437.0:
            break
        spent += amount
        accepted += 1
    return accepted
