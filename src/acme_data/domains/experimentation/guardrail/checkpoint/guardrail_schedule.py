"""Guardrail schedules: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GuardrailScheduleStatus(StrEnum):
    """Where a guardrail schedule is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class GuardrailSchedule:
    """A guardrail schedule as the guardrail team keeps it."""

    code: str
    name: str
    limit: int
    phone: str
    checksum: str
    sequence: int
    capacity: int
    reviewer: str
    approved: bool
    status: GuardrailScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GuardrailScheduleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: GuardrailScheduleStatus) -> bool:
        match self.status:
            case GuardrailScheduleStatus.CREATED:
                match next_:
                    case GuardrailScheduleStatus.PUBLISHED | GuardrailScheduleStatus.RETIRED:
                        return True
                return False
            case GuardrailScheduleStatus.VALIDATED:
                match next_:
                    case GuardrailScheduleStatus.PUBLISHED | GuardrailScheduleStatus.RETIRED:
                        return True
                return False
            case GuardrailScheduleStatus.PUBLISHED:
                return next_ == GuardrailScheduleStatus.RETIRED
        return False

    def move_to(self, next_: GuardrailScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"guardrail schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_value(self) -> float:
        return round(float(self.limit) - float(self.sequence), 2)

    def copy(self) -> GuardrailSchedule:
        return GuardrailSchedule(
            code=self.code,
            name=self.name,
            limit=self.limit,
            phone=self.phone,
            checksum=self.checksum,
            sequence=self.sequence,
            capacity=self.capacity,
            reviewer=self.reviewer,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_guardrail_schedule(code: str, name: str) -> GuardrailSchedule:
    """Starts a guardrail schedule in status created."""
    return GuardrailSchedule(
        code=code,
        name=name,
        limit=0,
        phone="",
        checksum="",
        sequence=0,
        capacity=0,
        reviewer="",
        approved=False,
        status=GuardrailScheduleStatus.CREATED,
    )


class GuardrailScheduleRule(Protocol):
    """A rule a guardrail schedule must pass. Check returns its problems, or none."""

    def check(self, item: GuardrailSchedule) -> list[str]: ...


@dataclass
class GuardrailScheduleNameLengthRule:
    max_length: int

    def check(self, item: GuardrailSchedule) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GuardrailScheduleLimitRangeRule:
    min: int
    max: int

    def check(self, item: GuardrailSchedule) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GuardrailScheduleSequenceRangeRule:
    min: int
    max: int

    def check(self, item: GuardrailSchedule) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GuardrailScheduleValidator:
    """Runs every rule of a guardrail schedule."""

    rules: list[GuardrailScheduleRule]

    def validate(self, item: GuardrailSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GuardrailSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GuardrailSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_guardrail_schedule_validator() -> GuardrailScheduleValidator:
    return GuardrailScheduleValidator(
        rules=[GuardrailScheduleNameLengthRule(max_length=80), GuardrailScheduleLimitRangeRule(min=16, max=1000), GuardrailScheduleSequenceRangeRule(min=64, max=1000)],
    )


class GuardrailScheduleStore(Protocol):
    """Keeps guardrail schedules by code."""

    def find(self, code: str) -> GuardrailSchedule | None: ...

    def save(self, item: GuardrailSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GuardrailSchedule]: ...


@dataclass
class MemoryGuardrailScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GuardrailSchedule]
    order: list[str]

    def find(self, code: str) -> GuardrailSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GuardrailSchedule) -> None:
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

    def list(self) -> list[GuardrailSchedule]:
        out: list[GuardrailSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_guardrail_schedule_store() -> GuardrailScheduleStore:
    return MemoryGuardrailScheduleStore(items={}, order=[])


@dataclass
class CachedGuardrailScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGuardrailScheduleStore
    entries: dict[str, GuardrailSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GuardrailSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GuardrailSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GuardrailSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GuardrailSchedule]:
        return self.inner.list()


def new_cached_guardrail_schedule_store(
    inner: MemoryGuardrailScheduleStore,
    ttl: int,
    clock: Clock,
) -> GuardrailScheduleStore:
    return CachedGuardrailScheduleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class GuardrailScheduleQuery:
    """Selects guardrail schedules. Empty fields match all."""

    name: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: GuardrailSchedule) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GuardrailSchedule]) -> list[GuardrailSchedule]:
        matched: list[GuardrailSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_guardrail_schedules(
    store: GuardrailScheduleStore,
    query: GuardrailScheduleQuery,
) -> list[GuardrailSchedule]:
    return query.apply(store.list())


class GuardrailScheduleModifier(Protocol):
    """One step of the guardrail schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GuardrailSchedule, value: float) -> float: ...


@dataclass
class MinimumGuardrailScheduleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GuardrailSchedule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedGuardrailScheduleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GuardrailSchedule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredGuardrailScheduleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GuardrailSchedule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentGuardrailScheduleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GuardrailSchedule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GuardrailScheduleEngine:
    """Runs the guardrail schedule steps in order and keeps a trace of each."""

    steps: list[GuardrailScheduleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: GuardrailSchedule) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GuardrailSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_guardrail_schedule_engine(flags: Registry) -> GuardrailScheduleEngine:
    return GuardrailScheduleEngine(
        steps=[MinimumGuardrailScheduleAdjuster(minimum=7.9), FlaggedGuardrailScheduleAdjuster(flags=flags, flag="guardrail-schedule-adaptive", percent=-8.3), TieredGuardrailScheduleAdjuster(bounds=[673.0, 6817.0, 8078.0], rates=[1.18, 1.0, 0.84]), PercentGuardrailScheduleAdjuster(percent=-5.9)],
        trace=[],
        floor=1.6,
        ceiling=40576.8,
    )


@dataclass
class GuardrailScheduleReport:
    """Totals of guardrail schedules by name."""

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


def build_guardrail_schedule_report(
    title: str,
    items: list[GuardrailSchedule],
    clock: Clock,
) -> GuardrailScheduleReport:
    groups: dict[str, list[GuardrailSchedule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GuardrailSchedule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_value()), 2)
        counts[key] = len(members)
    return GuardrailScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GuardrailScheduleWorkflow:
    """Moves guardrail schedules through their life cycle and keeps a journal of what it did."""

    store: GuardrailScheduleStore
    validator: GuardrailScheduleValidator
    clock: Clock
    journal: list[str]
    engine: GuardrailScheduleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(GuardrailScheduleStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GuardrailScheduleStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail schedule {code} not found")
        result = self.engine.run(item)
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


def new_guardrail_schedule_workflow(
    store: GuardrailScheduleStore,
    clock: Clock,
    flags: Registry,
) -> GuardrailScheduleWorkflow:
    return GuardrailScheduleWorkflow(
        store=store,
        validator=default_guardrail_schedule_validator(),
        clock=clock,
        journal=[],
        engine=default_guardrail_schedule_engine(flags),
    )


def merge_guardrail_schedule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def guardrail_schedule_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def normalize_guardrail_schedule_code(code: str) -> str:
    """Puts a guardrail schedule code in its canonical GS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GS-"):
        return clean
    return f"GS-{clean.replace(' ', '-')}"


def guardrail_schedule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.34
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
