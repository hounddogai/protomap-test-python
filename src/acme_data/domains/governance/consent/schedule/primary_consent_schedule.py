"""Primary consent schedules: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryConsentScheduleStatus(StrEnum):
    """Where a primary consent schedule is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PrimaryConsentSchedule:
    """The record of a primary consent schedule and its current status."""

    code: str
    label: str
    schema_version: int
    drift: float
    sample_rate: float
    source: str
    batch_size: int
    country: str
    priority: int
    threshold: float
    status: PrimaryConsentScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryConsentScheduleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PrimaryConsentScheduleStatus) -> bool:
        match self.status:
            case PrimaryConsentScheduleStatus.PLANNED:
                match next_:
                    case PrimaryConsentScheduleStatus.IN_PROGRESS | PrimaryConsentScheduleStatus.COMPLETED:
                        return True
                return False
            case PrimaryConsentScheduleStatus.SCHEDULED:
                return next_ == PrimaryConsentScheduleStatus.COMPLETED or next_ == PrimaryConsentScheduleStatus.CANCELLED
            case PrimaryConsentScheduleStatus.IN_PROGRESS:
                match next_:
                    case PrimaryConsentScheduleStatus.COMPLETED | PrimaryConsentScheduleStatus.CANCELLED:
                        return True
                return False
            case PrimaryConsentScheduleStatus.COMPLETED:
                match next_:
                    case PrimaryConsentScheduleStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryConsentScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary consent schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_load(self) -> float:
        return round(self.drift + float(self.schema_version), 2)

    def copy(self) -> PrimaryConsentSchedule:
        return PrimaryConsentSchedule(
            code=self.code,
            label=self.label,
            schema_version=self.schema_version,
            drift=self.drift,
            sample_rate=self.sample_rate,
            source=self.source,
            batch_size=self.batch_size,
            country=self.country,
            priority=self.priority,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_primary_consent_schedule(code: str, label: str) -> PrimaryConsentSchedule:
    """Starts a primary consent schedule in status planned."""
    return PrimaryConsentSchedule(
        code=code,
        label=label,
        schema_version=0,
        drift=0.0,
        sample_rate=0.0,
        source="",
        batch_size=0,
        country="",
        priority=0,
        threshold=0.0,
        status=PrimaryConsentScheduleStatus.PLANNED,
    )


class PrimaryConsentScheduleRule(Protocol):
    """A rule a primary consent schedule must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryConsentSchedule) -> list[str]: ...


@dataclass
class PrimaryConsentScheduleAllowedCodeRule:
    allowed: list[str]

    def check(self, item: PrimaryConsentSchedule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is not allowed"]
        return []


@dataclass
class PrimaryConsentScheduleRequiredCodeRule:
    message: str

    def check(self, item: PrimaryConsentSchedule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryConsentScheduleCountryLengthRule:
    max_length: int

    def check(self, item: PrimaryConsentSchedule) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryConsentScheduleCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryConsentSchedule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryConsentScheduleSourceLengthRule:
    max_length: int

    def check(self, item: PrimaryConsentSchedule) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryConsentScheduleValidator:
    """Runs every rule of a primary consent schedule."""

    rules: list[PrimaryConsentScheduleRule]

    def validate(self, item: PrimaryConsentSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryConsentSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryConsentSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_consent_schedule_validator() -> PrimaryConsentScheduleValidator:
    return PrimaryConsentScheduleValidator(
        rules=[PrimaryConsentScheduleAllowedCodeRule(allowed=["manual"]), PrimaryConsentScheduleRequiredCodeRule(message="primary consent schedule needs a value"), PrimaryConsentScheduleCountryLengthRule(max_length=86400), PrimaryConsentScheduleCodePrefixRule(prefix="OPS"), PrimaryConsentScheduleSourceLengthRule(max_length=3600)],
    )


class PrimaryConsentScheduleStore(Protocol):
    """Keeps primary consent schedules by code."""

    def find(self, code: str) -> PrimaryConsentSchedule | None: ...

    def save(self, item: PrimaryConsentSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryConsentSchedule]: ...


@dataclass
class MemoryPrimaryConsentScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryConsentSchedule]
    order: list[str]

    def find(self, code: str) -> PrimaryConsentSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryConsentSchedule) -> None:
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

    def list(self) -> list[PrimaryConsentSchedule]:
        out: list[PrimaryConsentSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_consent_schedule_store() -> PrimaryConsentScheduleStore:
    return MemoryPrimaryConsentScheduleStore(items={}, order=[])


@dataclass
class CachedPrimaryConsentScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryConsentScheduleStore
    entries: dict[str, PrimaryConsentSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryConsentSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryConsentSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryConsentSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryConsentSchedule]:
        return self.inner.list()


def new_cached_primary_consent_schedule_store(
    inner: MemoryPrimaryConsentScheduleStore,
    ttl: int,
    clock: Clock,
) -> PrimaryConsentScheduleStore:
    return CachedPrimaryConsentScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryConsentScheduleQuery:
    """Selects primary consent schedules. Empty fields match all."""

    source: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryConsentSchedule) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryConsentSchedule]) -> list[PrimaryConsentSchedule]:
        matched: list[PrimaryConsentSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_consent_schedules(
    store: PrimaryConsentScheduleStore,
    query: PrimaryConsentScheduleQuery,
) -> list[PrimaryConsentSchedule]:
    return query.apply(store.list())


class PrimaryConsentScheduleAdjuster(Protocol):
    """One step of the primary consent schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryConsentSchedule, value: float) -> float: ...


@dataclass
class TieredPrimaryConsentScheduleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryConsentSchedule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PrimaryConsentSchedulePriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: PrimaryConsentSchedule, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class MinimumPrimaryConsentScheduleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryConsentSchedule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingPrimaryConsentScheduleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryConsentSchedule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapPrimaryConsentScheduleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryConsentSchedule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedPrimaryConsentScheduleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryConsentSchedule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PrimaryConsentScheduleEngine:
    """Runs the primary consent schedule steps in order and keeps a trace of each."""

    steps: list[PrimaryConsentScheduleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PrimaryConsentSchedule) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[PrimaryConsentSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_primary_consent_schedule_engine(flags: Registry) -> PrimaryConsentScheduleEngine:
    return PrimaryConsentScheduleEngine(
        steps=[TieredPrimaryConsentScheduleAdjuster(bounds=[1108.0, 4863.0, 8005.0, 8074.0], rates=[1.04, 1.04, 1.11, 1.17]), PrimaryConsentSchedulePriorityOffsetAdjuster(weight=0.95), MinimumPrimaryConsentScheduleAdjuster(minimum=9.7), RoundingPrimaryConsentScheduleAdjuster(step=0.1), CapPrimaryConsentScheduleAdjuster(cap=44695.0), FlaggedPrimaryConsentScheduleAdjuster(flags=flags, flag="primary-consent-schedule-legacy", percent=0.1)],
        trace=[],
        floor=4.6,
        ceiling=68461.1,
    )


@dataclass
class PrimaryConsentScheduleReport:
    """Totals of primary consent schedules by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_primary_consent_schedule_report(
    title: str,
    items: list[PrimaryConsentSchedule],
    clock: Clock,
) -> PrimaryConsentScheduleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryConsentScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimaryConsentScheduleCoordinator:
    """Moves primary consent schedules through their life cycle and keeps a journal of what it did."""

    store: PrimaryConsentScheduleStore
    validator: PrimaryConsentScheduleValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryConsentScheduleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary consent schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryConsentScheduleStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary consent schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryConsentScheduleStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary consent schedule {code} not found")
        result = self.engine.compute(item)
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


def new_primary_consent_schedule_coordinator(
    store: PrimaryConsentScheduleStore,
    clock: Clock,
    flags: Registry,
) -> PrimaryConsentScheduleCoordinator:
    return PrimaryConsentScheduleCoordinator(
        store=store,
        validator=default_primary_consent_schedule_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_consent_schedule_engine(flags),
    )


def primary_consent_schedule_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def probe_primary_consent_schedule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-consent-schedule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_primary_consent_schedule(score: float) -> str:
    """Names the band a primary consent schedule score falls in."""
    if score < 32.7:
        return "low"
    if score < 64.8:
        return "minimal"
    if score < 73.7:
        return "ok"
    return "medium"


def primary_consent_schedule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400
