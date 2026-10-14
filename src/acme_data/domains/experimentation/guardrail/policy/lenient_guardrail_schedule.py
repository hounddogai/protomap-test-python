"""Lenient guardrail schedules: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LenientGuardrailScheduleStatus(StrEnum):
    """Where a lenient guardrail schedule is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LenientGuardrailSchedule:
    """A lenient guardrail schedule as the guardrail team keeps it."""

    code: str
    name: str
    watermark: int
    rate: float
    version: int
    external_ref: str
    status: LenientGuardrailScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientGuardrailScheduleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LenientGuardrailScheduleStatus) -> bool:
        match self.status:
            case LenientGuardrailScheduleStatus.PLANNED:
                return next_ == LenientGuardrailScheduleStatus.SCHEDULED or next_ == LenientGuardrailScheduleStatus.CANCELLED
            case LenientGuardrailScheduleStatus.SCHEDULED:
                match next_:
                    case LenientGuardrailScheduleStatus.IN_PROGRESS | LenientGuardrailScheduleStatus.COMPLETED:
                        return True
                return False
            case LenientGuardrailScheduleStatus.IN_PROGRESS:
                return next_ == LenientGuardrailScheduleStatus.COMPLETED or next_ == LenientGuardrailScheduleStatus.CANCELLED
            case LenientGuardrailScheduleStatus.COMPLETED:
                return next_ == LenientGuardrailScheduleStatus.CANCELLED
        return False

    def move_to(self, next_: LenientGuardrailScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient guardrail schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_load(self) -> float:
        return round(float(self.version) * float(self.watermark), 2)

    def copy(self) -> LenientGuardrailSchedule:
        return LenientGuardrailSchedule(
            code=self.code,
            name=self.name,
            watermark=self.watermark,
            rate=self.rate,
            version=self.version,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_lenient_guardrail_schedule(code: str, name: str) -> LenientGuardrailSchedule:
    """Starts a lenient guardrail schedule in status planned."""
    return LenientGuardrailSchedule(
        code=code,
        name=name,
        watermark=0,
        rate=0.0,
        version=0,
        external_ref="",
        status=LenientGuardrailScheduleStatus.PLANNED,
    )


class LenientGuardrailScheduleRule(Protocol):
    """A rule a lenient guardrail schedule must pass. Check returns its problems, or none."""

    def check(self, item: LenientGuardrailSchedule) -> list[str]: ...


@dataclass
class LenientGuardrailScheduleRequiredExternalRefRule:
    message: str

    def check(self, item: LenientGuardrailSchedule) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientGuardrailScheduleNameLengthRule:
    max_length: int

    def check(self, item: LenientGuardrailSchedule) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientGuardrailScheduleRequiredCodeRule:
    message: str

    def check(self, item: LenientGuardrailSchedule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientGuardrailScheduleRateRangeRule:
    min: float
    max: float

    def check(self, item: LenientGuardrailSchedule) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientGuardrailScheduleRequiredNameRule:
    message: str

    def check(self, item: LenientGuardrailSchedule) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientGuardrailScheduleValidator:
    """Runs every rule of a lenient guardrail schedule."""

    rules: list[LenientGuardrailScheduleRule]

    def validate(self, item: LenientGuardrailSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientGuardrailSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientGuardrailSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_guardrail_schedule_validator() -> LenientGuardrailScheduleValidator:
    return LenientGuardrailScheduleValidator(
        rules=[LenientGuardrailScheduleRequiredExternalRefRule(message="lenient guardrail schedule needs this field"), LenientGuardrailScheduleNameLengthRule(max_length=16), LenientGuardrailScheduleRequiredCodeRule(message="lenient guardrail schedule needs a value"), LenientGuardrailScheduleRateRangeRule(min=1.2, max=4377.6), LenientGuardrailScheduleRequiredNameRule(message="lenient guardrail schedule needs an entry")],
    )


class LenientGuardrailScheduleStore(Protocol):
    """Keeps lenient guardrail schedules by code."""

    def find(self, code: str) -> LenientGuardrailSchedule | None: ...

    def save(self, item: LenientGuardrailSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientGuardrailSchedule]: ...


@dataclass
class MemoryLenientGuardrailScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientGuardrailSchedule]
    order: list[str]

    def find(self, code: str) -> LenientGuardrailSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientGuardrailSchedule) -> None:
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

    def list(self) -> list[LenientGuardrailSchedule]:
        out: list[LenientGuardrailSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_guardrail_schedule_store() -> LenientGuardrailScheduleStore:
    return MemoryLenientGuardrailScheduleStore(items={}, order=[])


@dataclass
class CachedLenientGuardrailScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientGuardrailScheduleStore
    entries: dict[str, LenientGuardrailSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientGuardrailSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientGuardrailSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientGuardrailSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientGuardrailSchedule]:
        return self.inner.list()


def new_cached_lenient_guardrail_schedule_store(
    inner: MemoryLenientGuardrailScheduleStore,
    ttl: int,
    clock: Clock,
) -> LenientGuardrailScheduleStore:
    return CachedLenientGuardrailScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientGuardrailScheduleQuery:
    """Selects lenient guardrail schedules. Empty fields match all."""

    name: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientGuardrailSchedule) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientGuardrailSchedule]) -> list[LenientGuardrailSchedule]:
        matched: list[LenientGuardrailSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_guardrail_schedules(
    store: LenientGuardrailScheduleStore,
    query: LenientGuardrailScheduleQuery,
) -> list[LenientGuardrailSchedule]:
    return query.apply(store.list())


class LenientGuardrailScheduleStep(Protocol):
    """One step of the lenient guardrail schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientGuardrailSchedule, value: float) -> float: ...


@dataclass
class NameLenientGuardrailScheduleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: LenientGuardrailSchedule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingLenientGuardrailScheduleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientGuardrailSchedule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumLenientGuardrailScheduleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientGuardrailSchedule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredLenientGuardrailScheduleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientGuardrailSchedule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentLenientGuardrailScheduleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientGuardrailSchedule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientGuardrailScheduleEngine:
    """Runs the lenient guardrail schedule steps in order and keeps a trace of each."""

    steps: list[LenientGuardrailScheduleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LenientGuardrailSchedule) -> float:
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

    def evaluate_all(self, items: list[LenientGuardrailSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_lenient_guardrail_schedule_engine() -> LenientGuardrailScheduleEngine:
    return LenientGuardrailScheduleEngine(
        steps=[NameLenientGuardrailScheduleAdjuster(factors={"west": 1.02, "north": 1.32}), RoundingLenientGuardrailScheduleAdjuster(step=1.0), MinimumLenientGuardrailScheduleAdjuster(minimum=10.4), TieredLenientGuardrailScheduleAdjuster(bounds=[360.0, 6617.0, 6694.0], rates=[1.19, 0.89, 1.05]), PercentLenientGuardrailScheduleAdjuster(percent=14.8)],
        trace=[],
        floor=3.9,
        ceiling=17865.2,
    )


@dataclass
class LenientGuardrailScheduleView:
    """How screens and exports show a lenient guardrail schedule."""

    code: str
    name: str
    watermark: str
    rate: str
    version_text: str
    external_ref_text: str
    status_label: str


def to_lenient_guardrail_schedule_view(item: LenientGuardrailSchedule) -> LenientGuardrailScheduleView:
    return LenientGuardrailScheduleView(
        code=truncate(item.code, 40),
        name=item.name,
        watermark=str(item.watermark),
        rate=format(item.rate, ".2f"),
        version_text=str(item.version),
        external_ref_text=truncate(item.external_ref, 64),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_guardrail_schedule_views(
    items: list[LenientGuardrailSchedule],
) -> list[LenientGuardrailScheduleView]:
    views: list[LenientGuardrailScheduleView] = []
    for item in items:
        views.append(to_lenient_guardrail_schedule_view(item))
    return views


def sum_lenient_guardrail_schedule_view(view: LenientGuardrailScheduleView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_rate = float(view.rate)
    parsed_version = int(view.version_text)
    return float(parsed_watermark) + parsed_rate + float(parsed_version)


@dataclass
class LenientGuardrailScheduleReport:
    """Totals of lenient guardrail schedules by name."""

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


def build_lenient_guardrail_schedule_report(
    title: str,
    items: list[LenientGuardrailSchedule],
    clock: Clock,
) -> LenientGuardrailScheduleReport:
    groups: dict[str, list[LenientGuardrailSchedule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientGuardrailSchedule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return LenientGuardrailScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientGuardrailScheduleService:
    """Moves lenient guardrail schedules through their life cycle and keeps a journal of what it did."""

    store: LenientGuardrailScheduleStore
    validator: LenientGuardrailScheduleValidator
    clock: Clock
    journal: list[str]
    engine: LenientGuardrailScheduleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient guardrail schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientGuardrailScheduleStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient guardrail schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientGuardrailScheduleStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient guardrail schedule {code} not found")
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


def new_lenient_guardrail_schedule_service(
    store: LenientGuardrailScheduleStore,
    clock: Clock,
) -> LenientGuardrailScheduleService:
    return LenientGuardrailScheduleService(
        store=store,
        validator=default_lenient_guardrail_schedule_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_guardrail_schedule_engine(),
    )


def normalize_lenient_guardrail_schedule_code(code: str) -> str:
    """Puts a lenient guardrail schedule code in its canonical LGS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LGS-"):
        return clean
    return f"LGS-{clean.replace(' ', '-')}"


def lenient_guardrail_schedule_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def classify_lenient_guardrail_schedule(score: float) -> str:
    """Names the band a lenient guardrail schedule score falls in."""
    if score < 35.6:
        return "critical"
    if score < 36.6:
        return "ok"
    if score < 48.9:
        return "medium"
    if score < 48.9:
        return "minimal"
    return "high"
