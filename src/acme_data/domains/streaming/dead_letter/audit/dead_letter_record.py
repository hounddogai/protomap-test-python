"""Dead letter records: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DeadLetterRecordStatus(StrEnum):
    """Where a dead letter record is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class DeadLetterRecord:
    """One dead letter record, with what the planners need to act on it."""

    code: str
    name: str
    summary: str
    quantity: int
    grace_days: int
    currency: str
    attributes: dict[str, str]
    channel: str
    status: DeadLetterRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeadLetterRecordStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: DeadLetterRecordStatus) -> bool:
        match self.status:
            case DeadLetterRecordStatus.PROPOSED:
                match next_:
                    case DeadLetterRecordStatus.APPROVED | DeadLetterRecordStatus.WITHDRAWN:
                        return True
                return False
            case DeadLetterRecordStatus.APPROVED:
                match next_:
                    case DeadLetterRecordStatus.REJECTED | DeadLetterRecordStatus.WITHDRAWN:
                        return True
                return False
            case DeadLetterRecordStatus.REJECTED:
                match next_:
                    case DeadLetterRecordStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: DeadLetterRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dead letter record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_load(self) -> float:
        return round(float(self.grace_days) - float(self.quantity), 2)

    def copy(self) -> DeadLetterRecord:
        return DeadLetterRecord(
            code=self.code,
            name=self.name,
            summary=self.summary,
            quantity=self.quantity,
            grace_days=self.grace_days,
            currency=self.currency,
            attributes=self.attributes,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_dead_letter_record(code: str, name: str) -> DeadLetterRecord:
    """Starts a dead letter record in status proposed."""
    return DeadLetterRecord(
        code=code,
        name=name,
        summary="",
        quantity=0,
        grace_days=0,
        currency="",
        attributes={},
        channel="",
        status=DeadLetterRecordStatus.PROPOSED,
    )


class DeadLetterRecordRule(Protocol):
    """A rule a dead letter record must pass. Check returns its problems, or none."""

    def check(self, item: DeadLetterRecord) -> list[str]: ...


@dataclass
class DeadLetterRecordCurrencyLengthRule:
    max_length: int

    def check(self, item: DeadLetterRecord) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeadLetterRecordNameLengthRule:
    max_length: int

    def check(self, item: DeadLetterRecord) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeadLetterRecordQuantityRangeRule:
    min: int
    max: int

    def check(self, item: DeadLetterRecord) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DeadLetterRecordValidator:
    """Runs every rule of a dead letter record."""

    rules: list[DeadLetterRecordRule]

    def validate(self, item: DeadLetterRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DeadLetterRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeadLetterRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dead_letter_record_validator() -> DeadLetterRecordValidator:
    return DeadLetterRecordValidator(
        rules=[DeadLetterRecordCurrencyLengthRule(max_length=3600), DeadLetterRecordNameLengthRule(max_length=1000), DeadLetterRecordQuantityRangeRule(min=32, max=32)],
    )


class DeadLetterRecordStore(Protocol):
    """Keeps dead letter records by code."""

    def find(self, code: str) -> DeadLetterRecord | None: ...

    def save(self, item: DeadLetterRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeadLetterRecord]: ...


@dataclass
class MemoryDeadLetterRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeadLetterRecord]
    order: list[str]

    def find(self, code: str) -> DeadLetterRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeadLetterRecord) -> None:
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

    def list(self) -> list[DeadLetterRecord]:
        out: list[DeadLetterRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dead_letter_record_store() -> DeadLetterRecordStore:
    return MemoryDeadLetterRecordStore(items={}, order=[])


@dataclass
class CachedDeadLetterRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeadLetterRecordStore
    entries: dict[str, DeadLetterRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeadLetterRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeadLetterRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeadLetterRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeadLetterRecord]:
        return self.inner.list()


def new_cached_dead_letter_record_store(
    inner: MemoryDeadLetterRecordStore,
    ttl: int,
    clock: Clock,
) -> DeadLetterRecordStore:
    return CachedDeadLetterRecordStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DeadLetterRecordQuery:
    """Selects dead letter records. Empty fields match all."""

    channel: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: DeadLetterRecord) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeadLetterRecord]) -> list[DeadLetterRecord]:
        matched: list[DeadLetterRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dead_letter_records(store: DeadLetterRecordStore, query: DeadLetterRecordQuery) -> list[DeadLetterRecord]:
    return query.apply(store.list())


class DeadLetterRecordStep(Protocol):
    """One step of the dead letter record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeadLetterRecord, value: float) -> float: ...


@dataclass
class CapDeadLetterRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DeadLetterRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentDeadLetterRecordAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DeadLetterRecord, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ChannelDeadLetterRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: DeadLetterRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class DeadLetterRecordEngine:
    """Runs the dead letter record steps in order and keeps a trace of each."""

    steps: list[DeadLetterRecordStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DeadLetterRecord) -> float:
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

    def evaluate_all(self, items: list[DeadLetterRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_dead_letter_record_engine() -> DeadLetterRecordEngine:
    return DeadLetterRecordEngine(
        steps=[CapDeadLetterRecordAdjuster(cap=44958.0), PercentDeadLetterRecordAdjuster(percent=-9.7), ChannelDeadLetterRecordAdjuster(factors={"retail": 0.72, "east": 1.25})],
        trace=[],
        floor=0.7,
        ceiling=20131.1,
    )


@dataclass
class DeadLetterRecordView:
    """How screens and exports show a dead letter record."""

    code_text: str
    name: str
    summary: str
    quantity: str
    grace_days_text: str
    currency_text: str
    channel: str
    status_label: str


def to_dead_letter_record_view(item: DeadLetterRecord) -> DeadLetterRecordView:
    return DeadLetterRecordView(
        code_text=item.code,
        name=truncate(item.name, 40),
        summary=item.summary,
        quantity=str(item.quantity),
        grace_days_text=str(item.grace_days),
        currency_text=truncate(item.currency, 64),
        channel=item.channel,
        status_label=f"{item.status}".upper(),
    )


def to_dead_letter_record_views(items: list[DeadLetterRecord]) -> list[DeadLetterRecordView]:
    views: list[DeadLetterRecordView] = []
    for item in items:
        views.append(to_dead_letter_record_view(item))
    return views


def sum_dead_letter_record_view(view: DeadLetterRecordView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_grace_days = int(view.grace_days_text)
    return float(parsed_quantity) + float(parsed_grace_days)


@dataclass
class DeadLetterRecordReport:
    """Totals of dead letter records by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_dead_letter_record_report(
    title: str,
    items: list[DeadLetterRecord],
    clock: Clock,
) -> DeadLetterRecordReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return DeadLetterRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DeadLetterRecordCoordinator:
    """Moves dead letter records through their life cycle and keeps a journal of what it did."""

    store: DeadLetterRecordStore
    validator: DeadLetterRecordValidator
    clock: Clock
    journal: list[str]
    engine: DeadLetterRecordEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter record {code} not found")
        self.validator.require_valid(item)
        item.move_to(DeadLetterRecordStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DeadLetterRecordStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter record {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_dead_letter_record_coordinator(store: DeadLetterRecordStore, clock: Clock) -> DeadLetterRecordCoordinator:
    return DeadLetterRecordCoordinator(
        store=store,
        validator=default_dead_letter_record_validator(),
        clock=clock,
        journal=[],
        engine=default_dead_letter_record_engine(),
    )


def merge_dead_letter_record_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_dead_letter_record() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("dead-letter-record")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
