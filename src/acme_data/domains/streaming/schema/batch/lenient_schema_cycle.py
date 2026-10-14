"""Lenient schema cycles: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientSchemaCycleStatus(StrEnum):
    """Where a lenient schema cycle is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LenientSchemaCycle:
    """A lenient schema cycle as the schema team keeps it."""

    code: str
    label: str
    minimum: float
    job_id: str
    sequence: int
    row_count: int
    floor_value: float
    approved: bool
    ends_at: int
    status: LenientSchemaCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientSchemaCycleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LenientSchemaCycleStatus) -> bool:
        match self.status:
            case LenientSchemaCycleStatus.IDLE:
                return next_ == LenientSchemaCycleStatus.READY
            case LenientSchemaCycleStatus.WARMING:
                return next_ == LenientSchemaCycleStatus.READY
            case LenientSchemaCycleStatus.READY:
                match next_:
                    case LenientSchemaCycleStatus.STOPPED:
                        return True
                return False
            case LenientSchemaCycleStatus.DRAINING:
                match next_:
                    case LenientSchemaCycleStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientSchemaCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient schema cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def projected_value(self) -> float:
        return round(float(self.sequence) + self.floor_value, 2)

    def copy(self) -> LenientSchemaCycle:
        return LenientSchemaCycle(
            code=self.code,
            label=self.label,
            minimum=self.minimum,
            job_id=self.job_id,
            sequence=self.sequence,
            row_count=self.row_count,
            floor_value=self.floor_value,
            approved=self.approved,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_lenient_schema_cycle(code: str, label: str) -> LenientSchemaCycle:
    """Starts a lenient schema cycle in status idle."""
    return LenientSchemaCycle(
        code=code,
        label=label,
        minimum=0.0,
        job_id="",
        sequence=0,
        row_count=0,
        floor_value=0.0,
        approved=False,
        ends_at=0,
        status=LenientSchemaCycleStatus.IDLE,
    )


class LenientSchemaCycleRule(Protocol):
    """A rule a lenient schema cycle must pass. Check returns its problems, or none."""

    def check(self, item: LenientSchemaCycle) -> list[str]: ...


@dataclass
class LenientSchemaCycleJobIdLengthRule:
    max_length: int

    def check(self, item: LenientSchemaCycle) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientSchemaCycleRowCountRangeRule:
    min: int
    max: int

    def check(self, item: LenientSchemaCycle) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class LenientSchemaCycleRequiredCodeRule:
    message: str

    def check(self, item: LenientSchemaCycle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientSchemaCycleLabelLengthRule:
    max_length: int

    def check(self, item: LenientSchemaCycle) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientSchemaCycleFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: LenientSchemaCycle) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class LenientSchemaCycleApprovedGuardRule:
    limit: float

    def check(self, item: LenientSchemaCycle) -> list[str]:
        if item.approved and item.minimum > self.limit:
            return [f"minimum {item.minimum} exceeds {self.limit} while approved"]
        return []


@dataclass
class LenientSchemaCycleValidator:
    """Runs every rule of a lenient schema cycle."""

    rules: list[LenientSchemaCycleRule]

    def validate(self, item: LenientSchemaCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientSchemaCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientSchemaCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_schema_cycle_validator() -> LenientSchemaCycleValidator:
    return LenientSchemaCycleValidator(
        rules=[LenientSchemaCycleJobIdLengthRule(max_length=120), LenientSchemaCycleRowCountRangeRule(min=3600, max=3600), LenientSchemaCycleRequiredCodeRule(message="lenient schema cycle needs a value"), LenientSchemaCycleLabelLengthRule(max_length=64), LenientSchemaCycleFloorValueRangeRule(min=2.4, max=3490.1), LenientSchemaCycleApprovedGuardRule(limit=4.8)],
    )


class LenientSchemaCycleStore(Protocol):
    """Keeps lenient schema cycles by code."""

    def find(self, code: str) -> LenientSchemaCycle | None: ...

    def save(self, item: LenientSchemaCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientSchemaCycle]: ...


@dataclass
class MemoryLenientSchemaCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientSchemaCycle]
    order: list[str]

    def find(self, code: str) -> LenientSchemaCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientSchemaCycle) -> None:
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

    def list(self) -> list[LenientSchemaCycle]:
        out: list[LenientSchemaCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_schema_cycle_store() -> LenientSchemaCycleStore:
    return MemoryLenientSchemaCycleStore(items={}, order=[])


@dataclass
class CachedLenientSchemaCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientSchemaCycleStore
    entries: dict[str, LenientSchemaCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientSchemaCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientSchemaCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientSchemaCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientSchemaCycle]:
        return self.inner.list()


def new_cached_lenient_schema_cycle_store(
    inner: MemoryLenientSchemaCycleStore,
    ttl: int,
    clock: Clock,
) -> LenientSchemaCycleStore:
    return CachedLenientSchemaCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientSchemaCycleQuery:
    """Selects lenient schema cycles. Empty fields match all."""

    label: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientSchemaCycle) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientSchemaCycle]) -> list[LenientSchemaCycle]:
        matched: list[LenientSchemaCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_schema_cycles(
    store: LenientSchemaCycleStore,
    query: LenientSchemaCycleQuery,
) -> list[LenientSchemaCycle]:
    return query.apply(store.list())


class LenientSchemaCycleModifier(Protocol):
    """One step of the lenient schema cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientSchemaCycle, value: float) -> float: ...


@dataclass
class TieredLenientSchemaCycleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientSchemaCycle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingLenientSchemaCycleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientSchemaCycle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LabelLenientSchemaCycleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: LenientSchemaCycle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedLenientSchemaCycleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientSchemaCycle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientSchemaCycleEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: LenientSchemaCycle, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class LenientSchemaCycleEngine:
    """Runs the lenient schema cycle steps in order and keeps a trace of each."""

    steps: list[LenientSchemaCycleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LenientSchemaCycle) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[LenientSchemaCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_lenient_schema_cycle_engine(flags: Registry) -> LenientSchemaCycleEngine:
    return LenientSchemaCycleEngine(
        steps=[TieredLenientSchemaCycleAdjuster(bounds=[295.0, 7892.0], rates=[0.86, 0.81]), RoundingLenientSchemaCycleAdjuster(step=0.05), LabelLenientSchemaCycleAdjuster(factors={"retail": 0.76, "south": 0.97}), FlaggedLenientSchemaCycleAdjuster(flags=flags, flag="lenient-schema-cycle-regional", percent=0.7), LenientSchemaCycleEndsAtOffsetAdjuster(weight=1.45)],
        trace=[],
        floor=0.6,
        ceiling=32693.1,
    )


@dataclass
class LenientSchemaCycleView:
    """How screens and exports show a lenient schema cycle."""

    code: str
    label_text: str
    minimum: str
    job_id: str
    sequence: str
    row_count_text: str
    floor_value: str
    approved_text: str
    ends_at: str
    status_label: str


def to_lenient_schema_cycle_view(item: LenientSchemaCycle) -> LenientSchemaCycleView:
    return LenientSchemaCycleView(
        code=item.code,
        label_text=item.label,
        minimum=format(item.minimum, ".2f"),
        job_id=item.job_id,
        sequence=str(item.sequence),
        row_count_text=str(item.row_count),
        floor_value=format(item.floor_value, ".2f"),
        approved_text=f"{item.approved}",
        ends_at=str(item.ends_at),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_schema_cycle_views(items: list[LenientSchemaCycle]) -> list[LenientSchemaCycleView]:
    views: list[LenientSchemaCycleView] = []
    for item in items:
        views.append(to_lenient_schema_cycle_view(item))
    return views


def sum_lenient_schema_cycle_view(view: LenientSchemaCycleView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_sequence = int(view.sequence)
    parsed_row_count = int(view.row_count_text)
    return parsed_minimum + float(parsed_sequence) + float(parsed_row_count)


@dataclass
class LenientSchemaCycleReport:
    """Totals of lenient schema cycles by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_lenient_schema_cycle_report(
    title: str,
    items: list[LenientSchemaCycle],
    clock: Clock,
) -> LenientSchemaCycleReport:
    groups: dict[str, list[LenientSchemaCycle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientSchemaCycle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return LenientSchemaCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientSchemaCycleWorkflow:
    """Moves lenient schema cycles through their life cycle and keeps a journal of what it did."""

    store: LenientSchemaCycleStore
    validator: LenientSchemaCycleValidator
    clock: Clock
    journal: list[str]
    engine: LenientSchemaCycleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient schema cycle {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientSchemaCycleStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient schema cycle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientSchemaCycleStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient schema cycle {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_lenient_schema_cycle_workflow(
    store: LenientSchemaCycleStore,
    clock: Clock,
    flags: Registry,
) -> LenientSchemaCycleWorkflow:
    return LenientSchemaCycleWorkflow(
        store=store,
        validator=default_lenient_schema_cycle_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_schema_cycle_engine(flags),
    )


def probe_lenient_schema_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-schema-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def lenient_schema_cycle_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
