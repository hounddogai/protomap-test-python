"""Dead letter cycles: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DeadLetterCycleStatus(StrEnum):
    """Where a dead letter cycle is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DeadLetterCycle:
    """The record of a dead letter cycle and its current status."""

    code: str
    label: str
    channel: str
    external_ref: str
    retries: int
    revision: int
    freshness_hours: int
    sample_rate: float
    description: str
    status: DeadLetterCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeadLetterCycleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DeadLetterCycleStatus) -> bool:
        match self.status:
            case DeadLetterCycleStatus.PLANNED:
                match next_:
                    case DeadLetterCycleStatus.COMPLETED:
                        return True
                return False
            case DeadLetterCycleStatus.SCHEDULED:
                match next_:
                    case DeadLetterCycleStatus.IN_PROGRESS:
                        return True
                return False
            case DeadLetterCycleStatus.IN_PROGRESS:
                return next_ == DeadLetterCycleStatus.COMPLETED or next_ == DeadLetterCycleStatus.CANCELLED
            case DeadLetterCycleStatus.COMPLETED:
                match next_:
                    case DeadLetterCycleStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: DeadLetterCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dead letter cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_load(self) -> float:
        return round(float(self.retries) * float(self.revision), 2)

    def copy(self) -> DeadLetterCycle:
        return DeadLetterCycle(
            code=self.code,
            label=self.label,
            channel=self.channel,
            external_ref=self.external_ref,
            retries=self.retries,
            revision=self.revision,
            freshness_hours=self.freshness_hours,
            sample_rate=self.sample_rate,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_dead_letter_cycle(code: str, label: str) -> DeadLetterCycle:
    """Starts a dead letter cycle in status planned."""
    return DeadLetterCycle(
        code=code,
        label=label,
        channel="",
        external_ref="",
        retries=0,
        revision=0,
        freshness_hours=0,
        sample_rate=0.0,
        description="",
        status=DeadLetterCycleStatus.PLANNED,
    )


class DeadLetterCycleRule(Protocol):
    """A rule a dead letter cycle must pass. Check returns its problems, or none."""

    def check(self, item: DeadLetterCycle) -> list[str]: ...


@dataclass
class DeadLetterCycleSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: DeadLetterCycle) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DeadLetterCycleRequiredCodeRule:
    message: str

    def check(self, item: DeadLetterCycle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DeadLetterCycleRetriesRangeRule:
    min: int
    max: int

    def check(self, item: DeadLetterCycle) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DeadLetterCycleExternalRefLengthRule:
    max_length: int

    def check(self, item: DeadLetterCycle) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeadLetterCycleValidator:
    """Runs every rule of a dead letter cycle."""

    rules: list[DeadLetterCycleRule]

    def validate(self, item: DeadLetterCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DeadLetterCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeadLetterCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dead_letter_cycle_validator() -> DeadLetterCycleValidator:
    return DeadLetterCycleValidator(
        rules=[DeadLetterCycleSampleRateRangeRule(min=4.4, max=3015.8), DeadLetterCycleRequiredCodeRule(message="dead letter cycle needs this field"), DeadLetterCycleRetriesRangeRule(min=80, max=80), DeadLetterCycleExternalRefLengthRule(max_length=32)],
    )


class DeadLetterCycleStore(Protocol):
    """Keeps dead letter cycles by code."""

    def find(self, code: str) -> DeadLetterCycle | None: ...

    def save(self, item: DeadLetterCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeadLetterCycle]: ...


@dataclass
class MemoryDeadLetterCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeadLetterCycle]
    order: list[str]

    def find(self, code: str) -> DeadLetterCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeadLetterCycle) -> None:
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

    def list(self) -> list[DeadLetterCycle]:
        out: list[DeadLetterCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dead_letter_cycle_store() -> DeadLetterCycleStore:
    return MemoryDeadLetterCycleStore(items={}, order=[])


@dataclass
class CachedDeadLetterCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeadLetterCycleStore
    entries: dict[str, DeadLetterCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeadLetterCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeadLetterCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeadLetterCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeadLetterCycle]:
        return self.inner.list()


def new_cached_dead_letter_cycle_store(
    inner: MemoryDeadLetterCycleStore,
    ttl: int,
    clock: Clock,
) -> DeadLetterCycleStore:
    return CachedDeadLetterCycleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DeadLetterCycleQuery:
    """Selects dead letter cycles. Empty fields match all."""

    channel: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: DeadLetterCycle) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeadLetterCycle]) -> list[DeadLetterCycle]:
        matched: list[DeadLetterCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dead_letter_cycles(store: DeadLetterCycleStore, query: DeadLetterCycleQuery) -> list[DeadLetterCycle]:
    return query.apply(store.list())


class DeadLetterCycleStep(Protocol):
    """One step of the dead letter cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeadLetterCycle, value: float) -> float: ...


@dataclass
class PercentDeadLetterCycleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DeadLetterCycle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapDeadLetterCycleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DeadLetterCycle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class DeadLetterCycleSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: DeadLetterCycle, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class TieredDeadLetterCycleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DeadLetterCycle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedDeadLetterCycleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DeadLetterCycle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ChannelDeadLetterCycleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: DeadLetterCycle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class DeadLetterCycleEngine:
    """Runs the dead letter cycle steps in order and keeps a trace of each."""

    steps: list[DeadLetterCycleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DeadLetterCycle) -> float:
        current = item.effective_load()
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

    def evaluate_all(self, items: list[DeadLetterCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_dead_letter_cycle_engine(flags: Registry) -> DeadLetterCycleEngine:
    return DeadLetterCycleEngine(
        steps=[PercentDeadLetterCycleAdjuster(percent=-23.7), CapDeadLetterCycleAdjuster(cap=9014.0), DeadLetterCycleSampleRateOffsetAdjuster(weight=0.64), TieredDeadLetterCycleAdjuster(bounds=[3929.0, 8375.0], rates=[0.89, 1.12]), FlaggedDeadLetterCycleAdjuster(flags=flags, flag="dead-letter-cycle-scheduled", percent=7.2), ChannelDeadLetterCycleAdjuster(factors={"online": 0.77})],
        trace=[],
        floor=0.9,
        ceiling=33886.1,
    )


@dataclass
class DeadLetterCycleView:
    """How screens and exports show a dead letter cycle."""

    code: str
    label: str
    channel_text: str
    external_ref: str
    retries_text: str
    revision_text: str
    freshness_hours: str
    sample_rate: str
    description: str
    status_label: str


def to_dead_letter_cycle_view(item: DeadLetterCycle) -> DeadLetterCycleView:
    return DeadLetterCycleView(
        code=truncate(item.code, 120),
        label=item.label,
        channel_text=truncate(item.channel, 80),
        external_ref=item.external_ref,
        retries_text=str(item.retries),
        revision_text=str(item.revision),
        freshness_hours=str(item.freshness_hours),
        sample_rate=format(item.sample_rate, ".2f"),
        description=item.description,
        status_label=f"{item.status}".upper(),
    )


def to_dead_letter_cycle_views(items: list[DeadLetterCycle]) -> list[DeadLetterCycleView]:
    views: list[DeadLetterCycleView] = []
    for item in items:
        views.append(to_dead_letter_cycle_view(item))
    return views


def sum_dead_letter_cycle_view(view: DeadLetterCycleView) -> float:
    parsed_retries = int(view.retries_text)
    parsed_revision = int(view.revision_text)
    parsed_freshness_hours = int(view.freshness_hours)
    return float(parsed_retries) + float(parsed_revision) + float(parsed_freshness_hours)


@dataclass
class DeadLetterCycleReport:
    """Totals of dead letter cycles by channel."""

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


def build_dead_letter_cycle_report(title: str, items: list[DeadLetterCycle], clock: Clock) -> DeadLetterCycleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_load()
        counts[key] = counts.get(key, 0) + 1
    return DeadLetterCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DeadLetterCycleWorkflow:
    """Moves dead letter cycles through their life cycle and keeps a journal of what it did."""

    store: DeadLetterCycleStore
    validator: DeadLetterCycleValidator
    clock: Clock
    journal: list[str]
    engine: DeadLetterCycleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter cycle {code} not found")
        self.validator.require_valid(item)
        item.move_to(DeadLetterCycleStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter cycle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DeadLetterCycleStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter cycle {code} not found")
        result = self.engine.price(item)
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


def new_dead_letter_cycle_workflow(
    store: DeadLetterCycleStore,
    clock: Clock,
    flags: Registry,
) -> DeadLetterCycleWorkflow:
    return DeadLetterCycleWorkflow(
        store=store,
        validator=default_dead_letter_cycle_validator(),
        clock=clock,
        journal=[],
        engine=default_dead_letter_cycle_engine(flags),
    )


def dead_letter_cycle_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def merge_dead_letter_cycle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_dead_letter_cycle_code(code: str) -> str:
    """Puts a dead letter cycle code in its canonical DLC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DLC-"):
        return clean
    return f"DLC-{clean.replace(' ', '-')}"
