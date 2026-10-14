"""Tiered guardrail schedules: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class TieredGuardrailScheduleStatus(StrEnum):
    """Where a tiered guardrail schedule is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class TieredGuardrailSchedule:
    """The record of a tiered guardrail schedule and its current status."""

    code: str
    title: str
    owner_id: str
    grace_days: int
    discount: float
    external_ref: str
    row_count: int
    model_id: str
    visible: bool
    status: TieredGuardrailScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredGuardrailScheduleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: TieredGuardrailScheduleStatus) -> bool:
        match self.status:
            case TieredGuardrailScheduleStatus.CREATED:
                match next_:
                    case TieredGuardrailScheduleStatus.PUBLISHED:
                        return True
                return False
            case TieredGuardrailScheduleStatus.VALIDATED:
                match next_:
                    case TieredGuardrailScheduleStatus.PUBLISHED | TieredGuardrailScheduleStatus.RETIRED:
                        return True
                return False
            case TieredGuardrailScheduleStatus.PUBLISHED:
                match next_:
                    case TieredGuardrailScheduleStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredGuardrailScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered guardrail schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def adjusted_total(self) -> float:
        return round(float(self.grace_days) + float(self.row_count), 2)

    def copy(self) -> TieredGuardrailSchedule:
        return TieredGuardrailSchedule(
            code=self.code,
            title=self.title,
            owner_id=self.owner_id,
            grace_days=self.grace_days,
            discount=self.discount,
            external_ref=self.external_ref,
            row_count=self.row_count,
            model_id=self.model_id,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_tiered_guardrail_schedule(code: str, title: str) -> TieredGuardrailSchedule:
    """Starts a tiered guardrail schedule in status created."""
    return TieredGuardrailSchedule(
        code=code,
        title=title,
        owner_id="",
        grace_days=0,
        discount=0.0,
        external_ref="",
        row_count=0,
        model_id="",
        visible=False,
        status=TieredGuardrailScheduleStatus.CREATED,
    )


class TieredGuardrailScheduleRule(Protocol):
    """A rule a tiered guardrail schedule must pass. Check returns its problems, or none."""

    def check(self, item: TieredGuardrailSchedule) -> list[str]: ...


@dataclass
class TieredGuardrailScheduleOwnerIdLengthRule:
    max_length: int

    def check(self, item: TieredGuardrailSchedule) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredGuardrailScheduleRequiredOwnerIdRule:
    message: str

    def check(self, item: TieredGuardrailSchedule) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredGuardrailScheduleDiscountRangeRule:
    min: float
    max: float

    def check(self, item: TieredGuardrailSchedule) -> list[str]:
        value = item.discount
        if value < self.min or value > self.max:
            return [f"discount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredGuardrailScheduleExternalRefLengthRule:
    max_length: int

    def check(self, item: TieredGuardrailSchedule) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredGuardrailScheduleValidator:
    """Runs every rule of a tiered guardrail schedule."""

    rules: list[TieredGuardrailScheduleRule]

    def validate(self, item: TieredGuardrailSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredGuardrailSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredGuardrailSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_guardrail_schedule_validator() -> TieredGuardrailScheduleValidator:
    return TieredGuardrailScheduleValidator(
        rules=[TieredGuardrailScheduleOwnerIdLengthRule(max_length=3600), TieredGuardrailScheduleRequiredOwnerIdRule(message="tiered guardrail schedule needs an entry"), TieredGuardrailScheduleDiscountRangeRule(min=2.2, max=3675.5), TieredGuardrailScheduleExternalRefLengthRule(max_length=1000)],
    )


class TieredGuardrailScheduleStore(Protocol):
    """Keeps tiered guardrail schedules by code."""

    def find(self, code: str) -> TieredGuardrailSchedule | None: ...

    def save(self, item: TieredGuardrailSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredGuardrailSchedule]: ...


@dataclass
class MemoryTieredGuardrailScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredGuardrailSchedule]
    order: list[str]

    def find(self, code: str) -> TieredGuardrailSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredGuardrailSchedule) -> None:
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

    def list(self) -> list[TieredGuardrailSchedule]:
        out: list[TieredGuardrailSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_guardrail_schedule_store() -> TieredGuardrailScheduleStore:
    return MemoryTieredGuardrailScheduleStore(items={}, order=[])


@dataclass
class CachedTieredGuardrailScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredGuardrailScheduleStore
    entries: dict[str, TieredGuardrailSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredGuardrailSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredGuardrailSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredGuardrailSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredGuardrailSchedule]:
        return self.inner.list()


def new_cached_tiered_guardrail_schedule_store(
    inner: MemoryTieredGuardrailScheduleStore,
    ttl: int,
    clock: Clock,
) -> TieredGuardrailScheduleStore:
    return CachedTieredGuardrailScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredGuardrailScheduleQuery:
    """Selects tiered guardrail schedules. Empty fields match all."""

    title: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredGuardrailSchedule) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredGuardrailSchedule]) -> list[TieredGuardrailSchedule]:
        matched: list[TieredGuardrailSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_guardrail_schedules(
    store: TieredGuardrailScheduleStore,
    query: TieredGuardrailScheduleQuery,
) -> list[TieredGuardrailSchedule]:
    return query.apply(store.list())


class TieredGuardrailScheduleModifier(Protocol):
    """One step of the tiered guardrail schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredGuardrailSchedule, value: float) -> float: ...


@dataclass
class TieredGuardrailScheduleGraceDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus grace days times {self.weight}"

    def adjust(self, item: TieredGuardrailSchedule, value: float) -> float:
        return value + float(item.grace_days) * self.weight


@dataclass
class TitleTieredGuardrailScheduleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: TieredGuardrailSchedule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentTieredGuardrailScheduleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredGuardrailSchedule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredGuardrailScheduleEngine:
    """Runs the tiered guardrail schedule steps in order and keeps a trace of each."""

    steps: list[TieredGuardrailScheduleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: TieredGuardrailSchedule) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredGuardrailSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_tiered_guardrail_schedule_engine() -> TieredGuardrailScheduleEngine:
    return TieredGuardrailScheduleEngine(
        steps=[TieredGuardrailScheduleGraceDaysOffsetAdjuster(weight=1.13), TitleTieredGuardrailScheduleAdjuster(factors={"online": 1.33, "central": 0.8, "east": 1.09}), PercentTieredGuardrailScheduleAdjuster(percent=11.9)],
        trace=[],
        floor=2.2,
        ceiling=36562.8,
    )


@dataclass
class TieredGuardrailScheduleService:
    """Moves tiered guardrail schedules through their life cycle and keeps a journal of what it did."""

    store: TieredGuardrailScheduleStore
    validator: TieredGuardrailScheduleValidator
    clock: Clock
    journal: list[str]
    engine: TieredGuardrailScheduleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered guardrail schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredGuardrailScheduleStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered guardrail schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredGuardrailScheduleStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered guardrail schedule {code} not found")
        result = self.engine.compute(item)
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


def new_tiered_guardrail_schedule_service(
    store: TieredGuardrailScheduleStore,
    clock: Clock,
) -> TieredGuardrailScheduleService:
    return TieredGuardrailScheduleService(
        store=store,
        validator=default_tiered_guardrail_schedule_validator(),
        clock=clock,
        journal=[],
        engine=default_tiered_guardrail_schedule_engine(),
    )


def tiered_guardrail_schedule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 99064.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 99064.0:
            break
        spent += amount
        accepted += 1
    return accepted


def tiered_guardrail_schedule_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_tiered_guardrail_schedule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_tiered_guardrail_schedule_code(code: str) -> str:
    """Puts a tiered guardrail schedule code in its canonical TGS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TGS-"):
        return clean
    return f"TGS-{clean.replace(' ', '-')}"
