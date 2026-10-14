"""Masking rule batches: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class MaskingRuleBatchStatus(StrEnum):
    """Where a masking rule batch is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class MaskingRuleBatch:
    """The record of a masking rule batch and its current status."""

    code: str
    name: str
    amount: float
    country: str
    accuracy: float
    contact_email: str
    batch_size: int
    summary: str
    cost: float
    status: MaskingRuleBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MaskingRuleBatchStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: MaskingRuleBatchStatus) -> bool:
        match self.status:
            case MaskingRuleBatchStatus.REQUESTED:
                return next_ == MaskingRuleBatchStatus.GRANTED or next_ == MaskingRuleBatchStatus.REVOKED
            case MaskingRuleBatchStatus.GRANTED:
                match next_:
                    case MaskingRuleBatchStatus.REVOKED | MaskingRuleBatchStatus.EXPIRED:
                        return True
                return False
            case MaskingRuleBatchStatus.REVOKED:
                match next_:
                    case MaskingRuleBatchStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: MaskingRuleBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"masking rule batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_load(self) -> float:
        return round(self.amount * self.accuracy, 2)

    def copy(self) -> MaskingRuleBatch:
        return MaskingRuleBatch(
            code=self.code,
            name=self.name,
            amount=self.amount,
            country=self.country,
            accuracy=self.accuracy,
            contact_email=self.contact_email,
            batch_size=self.batch_size,
            summary=self.summary,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_masking_rule_batch(code: str, name: str) -> MaskingRuleBatch:
    """Starts a masking rule batch in status requested."""
    return MaskingRuleBatch(
        code=code,
        name=name,
        amount=0.0,
        country="",
        accuracy=0.0,
        contact_email="",
        batch_size=0,
        summary="",
        cost=0.0,
        status=MaskingRuleBatchStatus.REQUESTED,
    )


class MaskingRuleBatchRule(Protocol):
    """A rule a masking rule batch must pass. Check returns its problems, or none."""

    def check(self, item: MaskingRuleBatch) -> list[str]: ...


@dataclass
class MaskingRuleBatchCostRangeRule:
    min: float
    max: float

    def check(self, item: MaskingRuleBatch) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MaskingRuleBatchAllowedContactEmailRule:
    allowed: list[str]

    def check(self, item: MaskingRuleBatch) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.contact_email) in self.allowed:
            return [f"contact email {item.contact_email} is too long"]
        return []


@dataclass
class MaskingRuleBatchRequiredContactEmailRule:
    message: str

    def check(self, item: MaskingRuleBatch) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class MaskingRuleBatchCountryLengthRule:
    max_length: int

    def check(self, item: MaskingRuleBatch) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MaskingRuleBatchValidator:
    """Runs every rule of a masking rule batch."""

    rules: list[MaskingRuleBatchRule]

    def validate(self, item: MaskingRuleBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MaskingRuleBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MaskingRuleBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_masking_rule_batch_validator() -> MaskingRuleBatchValidator:
    return MaskingRuleBatchValidator(
        rules=[MaskingRuleBatchCostRangeRule(min=7.7, max=1446.2), MaskingRuleBatchAllowedContactEmailRule(allowed=[]), MaskingRuleBatchRequiredContactEmailRule(message="masking rule batch needs a value"), MaskingRuleBatchCountryLengthRule(max_length=255)],
    )


class MaskingRuleBatchStore(Protocol):
    """Keeps masking rule batches by code."""

    def find(self, code: str) -> MaskingRuleBatch | None: ...

    def save(self, item: MaskingRuleBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MaskingRuleBatch]: ...


@dataclass
class MemoryMaskingRuleBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MaskingRuleBatch]
    order: list[str]

    def find(self, code: str) -> MaskingRuleBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MaskingRuleBatch) -> None:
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

    def list(self) -> list[MaskingRuleBatch]:
        out: list[MaskingRuleBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_masking_rule_batch_store() -> MaskingRuleBatchStore:
    return MemoryMaskingRuleBatchStore(items={}, order=[])


@dataclass
class CachedMaskingRuleBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMaskingRuleBatchStore
    entries: dict[str, MaskingRuleBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MaskingRuleBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MaskingRuleBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MaskingRuleBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MaskingRuleBatch]:
        return self.inner.list()


def new_cached_masking_rule_batch_store(
    inner: MemoryMaskingRuleBatchStore,
    ttl: int,
    clock: Clock,
) -> MaskingRuleBatchStore:
    return CachedMaskingRuleBatchStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MaskingRuleBatchQuery:
    """Selects masking rule batches. Empty fields match all."""

    country: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: MaskingRuleBatch) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MaskingRuleBatch]) -> list[MaskingRuleBatch]:
        matched: list[MaskingRuleBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_masking_rule_batches(store: MaskingRuleBatchStore, query: MaskingRuleBatchQuery) -> list[MaskingRuleBatch]:
    return query.apply(store.list())


class MaskingRuleBatchFactor(Protocol):
    """One step of the masking rule batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MaskingRuleBatch, value: float) -> float: ...


@dataclass
class PercentMaskingRuleBatchAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MaskingRuleBatch, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CountryMaskingRuleBatchAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: MaskingRuleBatch, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MaskingRuleBatchAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: MaskingRuleBatch, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class CapMaskingRuleBatchAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MaskingRuleBatch, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumMaskingRuleBatchAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MaskingRuleBatch, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class MaskingRuleBatchEngine:
    """Runs the masking rule batch steps in order and keeps a trace of each."""

    steps: list[MaskingRuleBatchFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: MaskingRuleBatch) -> float:
        current = item.projected_load()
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

    def evaluate_all(self, items: list[MaskingRuleBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_masking_rule_batch_engine() -> MaskingRuleBatchEngine:
    return MaskingRuleBatchEngine(
        steps=[PercentMaskingRuleBatchAdjuster(percent=3.4), CountryMaskingRuleBatchAdjuster(factors={"north": 0.87, "central": 0.91}), MaskingRuleBatchAmountOffsetAdjuster(weight=0.73), CapMaskingRuleBatchAdjuster(cap=20176.0), MinimumMaskingRuleBatchAdjuster(minimum=4.4)],
        trace=[],
        floor=0.4,
        ceiling=88085.7,
    )


@dataclass
class MaskingRuleBatchView:
    """How screens and exports show a masking rule batch."""

    code_text: str
    name_text: str
    amount: str
    country: str
    accuracy_text: str
    contact_email: str
    batch_size_text: str
    summary_text: str
    cost: str
    status_label: str


def to_masking_rule_batch_view(item: MaskingRuleBatch) -> MaskingRuleBatchView:
    return MaskingRuleBatchView(
        code_text=item.code,
        name_text=item.name,
        amount=format(item.amount, ".2f"),
        country=item.country,
        accuracy_text=format(item.accuracy, ".2f"),
        contact_email=item.contact_email,
        batch_size_text=str(item.batch_size),
        summary_text=item.summary,
        cost=format(item.cost, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_masking_rule_batch_views(items: list[MaskingRuleBatch]) -> list[MaskingRuleBatchView]:
    views: list[MaskingRuleBatchView] = []
    for item in items:
        views.append(to_masking_rule_batch_view(item))
    return views


def sum_masking_rule_batch_view(view: MaskingRuleBatchView) -> float:
    parsed_amount = float(view.amount)
    parsed_accuracy = float(view.accuracy_text)
    parsed_batch_size = int(view.batch_size_text)
    return parsed_amount + parsed_accuracy + float(parsed_batch_size)


@dataclass
class MaskingRuleBatchReport:
    """Totals of masking rule batches by country."""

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


def build_masking_rule_batch_report(
    title: str,
    items: list[MaskingRuleBatch],
    clock: Clock,
) -> MaskingRuleBatchReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return MaskingRuleBatchReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class MaskingRuleBatchManager:
    """Moves masking rule batches through their life cycle and keeps a journal of what it did."""

    store: MaskingRuleBatchStore
    validator: MaskingRuleBatchValidator
    clock: Clock
    journal: list[str]
    engine: MaskingRuleBatchEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"masking rule batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(MaskingRuleBatchStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"masking rule batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MaskingRuleBatchStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"masking rule batch {code} not found")
        result = self.engine.run(item)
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


def new_masking_rule_batch_manager(store: MaskingRuleBatchStore, clock: Clock) -> MaskingRuleBatchManager:
    return MaskingRuleBatchManager(
        store=store,
        validator=default_masking_rule_batch_validator(),
        clock=clock,
        journal=[],
        engine=default_masking_rule_batch_engine(),
    )


def masking_rule_batch_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_masking_rule_batch_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
