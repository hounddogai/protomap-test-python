"""Strict domain checkpoints: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class StrictDomainCheckpointStatus(StrEnum):
    """Where a strict domain checkpoint is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class StrictDomainCheckpoint:
    """A strict domain checkpoint. Its code is unique within a tenant."""

    code: str
    title: str
    rate: float
    locale: str
    name: str
    notes: str
    watermark: int
    segment: str
    duration_minutes: int
    status: StrictDomainCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictDomainCheckpointStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: StrictDomainCheckpointStatus) -> bool:
        match self.status:
            case StrictDomainCheckpointStatus.DRAFT:
                return next_ == StrictDomainCheckpointStatus.PENDING or next_ == StrictDomainCheckpointStatus.SUSPENDED
            case StrictDomainCheckpointStatus.PENDING:
                return next_ == StrictDomainCheckpointStatus.ACTIVE or next_ == StrictDomainCheckpointStatus.CLOSED
            case StrictDomainCheckpointStatus.ACTIVE:
                match next_:
                    case StrictDomainCheckpointStatus.SUSPENDED | StrictDomainCheckpointStatus.CLOSED:
                        return True
                return False
            case StrictDomainCheckpointStatus.SUSPENDED:
                match next_:
                    case StrictDomainCheckpointStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictDomainCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict domain checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_volume(self) -> float:
        return round(float(self.duration_minutes) - self.rate, 2)

    def copy(self) -> StrictDomainCheckpoint:
        return StrictDomainCheckpoint(
            code=self.code,
            title=self.title,
            rate=self.rate,
            locale=self.locale,
            name=self.name,
            notes=self.notes,
            watermark=self.watermark,
            segment=self.segment,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_strict_domain_checkpoint(code: str, title: str) -> StrictDomainCheckpoint:
    """Starts a strict domain checkpoint in status draft."""
    return StrictDomainCheckpoint(
        code=code,
        title=title,
        rate=0.0,
        locale="",
        name="",
        notes="",
        watermark=0,
        segment="",
        duration_minutes=0,
        status=StrictDomainCheckpointStatus.DRAFT,
    )


class StrictDomainCheckpointRule(Protocol):
    """A rule a strict domain checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: StrictDomainCheckpoint) -> list[str]: ...


@dataclass
class StrictDomainCheckpointLocaleLengthRule:
    max_length: int

    def check(self, item: StrictDomainCheckpoint) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictDomainCheckpointWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: StrictDomainCheckpoint) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class StrictDomainCheckpointCodePrefixRule:
    prefix: str

    def check(self, item: StrictDomainCheckpoint) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StrictDomainCheckpointDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: StrictDomainCheckpoint) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictDomainCheckpointRateRangeRule:
    min: float
    max: float

    def check(self, item: StrictDomainCheckpoint) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class StrictDomainCheckpointValidator:
    """Runs every rule of a strict domain checkpoint."""

    rules: list[StrictDomainCheckpointRule]

    def validate(self, item: StrictDomainCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictDomainCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictDomainCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_domain_checkpoint_validator() -> StrictDomainCheckpointValidator:
    return StrictDomainCheckpointValidator(
        rules=[StrictDomainCheckpointLocaleLengthRule(max_length=1000), StrictDomainCheckpointWatermarkRangeRule(min=255, max=1000), StrictDomainCheckpointCodePrefixRule(prefix="REF"), StrictDomainCheckpointDurationMinutesRangeRule(min=16, max=120), StrictDomainCheckpointRateRangeRule(min=3.1, max=1883.4)],
    )


class StrictDomainCheckpointStore(Protocol):
    """Keeps strict domain checkpoints by code."""

    def find(self, code: str) -> StrictDomainCheckpoint | None: ...

    def save(self, item: StrictDomainCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictDomainCheckpoint]: ...


@dataclass
class MemoryStrictDomainCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictDomainCheckpoint]
    order: list[str]

    def find(self, code: str) -> StrictDomainCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictDomainCheckpoint) -> None:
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

    def list(self) -> list[StrictDomainCheckpoint]:
        out: list[StrictDomainCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_domain_checkpoint_store() -> StrictDomainCheckpointStore:
    return MemoryStrictDomainCheckpointStore(items={}, order=[])


@dataclass
class CachedStrictDomainCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictDomainCheckpointStore
    entries: dict[str, StrictDomainCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictDomainCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictDomainCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictDomainCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictDomainCheckpoint]:
        return self.inner.list()


def new_cached_strict_domain_checkpoint_store(
    inner: MemoryStrictDomainCheckpointStore,
    ttl: int,
    clock: Clock,
) -> StrictDomainCheckpointStore:
    return CachedStrictDomainCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictDomainCheckpointQuery:
    """Selects strict domain checkpoints. Empty fields match all."""

    locale: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictDomainCheckpoint) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictDomainCheckpoint]) -> list[StrictDomainCheckpoint]:
        matched: list[StrictDomainCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_domain_checkpoints(
    store: StrictDomainCheckpointStore,
    query: StrictDomainCheckpointQuery,
) -> list[StrictDomainCheckpoint]:
    return query.apply(store.list())


class StrictDomainCheckpointStep(Protocol):
    """One step of the strict domain checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictDomainCheckpoint, value: float) -> float: ...


@dataclass
class LocaleStrictDomainCheckpointAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: StrictDomainCheckpoint, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapStrictDomainCheckpointAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictDomainCheckpoint, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingStrictDomainCheckpointAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictDomainCheckpoint, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredStrictDomainCheckpointAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictDomainCheckpoint, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedStrictDomainCheckpointAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictDomainCheckpoint, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StrictDomainCheckpointRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: StrictDomainCheckpoint, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class StrictDomainCheckpointEngine:
    """Runs the strict domain checkpoint steps in order and keeps a trace of each."""

    steps: list[StrictDomainCheckpointStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: StrictDomainCheckpoint) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[StrictDomainCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_strict_domain_checkpoint_engine(flags: Registry) -> StrictDomainCheckpointEngine:
    return StrictDomainCheckpointEngine(
        steps=[LocaleStrictDomainCheckpointAdjuster(factors={"retail": 1.18, "north": 1.13, "east": 0.73}), CapStrictDomainCheckpointAdjuster(cap=6719.0), RoundingStrictDomainCheckpointAdjuster(step=1.0), TieredStrictDomainCheckpointAdjuster(bounds=[7224.0, 7711.0, 9912.0], rates=[0.99, 0.84, 1.06]), FlaggedStrictDomainCheckpointAdjuster(flags=flags, flag="strict-domain-checkpoint-manual", percent=4.4), StrictDomainCheckpointRateOffsetAdjuster(weight=0.55)],
        trace=[],
        floor=4.4,
        ceiling=33208.5,
    )


@dataclass
class StrictDomainCheckpointView:
    """How screens and exports show a strict domain checkpoint."""

    code_text: str
    title_text: str
    rate: str
    locale: str
    name: str
    notes_text: str
    watermark: str
    segment: str
    duration_minutes: str
    status_label: str


def to_strict_domain_checkpoint_view(item: StrictDomainCheckpoint) -> StrictDomainCheckpointView:
    return StrictDomainCheckpointView(
        code_text=truncate(item.code, 64),
        title_text=item.title,
        rate=format(item.rate, ".2f"),
        locale=item.locale,
        name=truncate(item.name, 120),
        notes_text=item.notes,
        watermark=str(item.watermark),
        segment=item.segment,
        duration_minutes=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_strict_domain_checkpoint_views(items: list[StrictDomainCheckpoint]) -> list[StrictDomainCheckpointView]:
    views: list[StrictDomainCheckpointView] = []
    for item in items:
        views.append(to_strict_domain_checkpoint_view(item))
    return views


def sum_strict_domain_checkpoint_view(view: StrictDomainCheckpointView) -> float:
    parsed_rate = float(view.rate)
    parsed_watermark = int(view.watermark)
    parsed_duration_minutes = int(view.duration_minutes)
    return parsed_rate + float(parsed_watermark) + float(parsed_duration_minutes)


@dataclass
class StrictDomainCheckpointCoordinator:
    """Moves strict domain checkpoints through their life cycle and keeps a journal of what it did."""

    store: StrictDomainCheckpointStore
    validator: StrictDomainCheckpointValidator
    clock: Clock
    journal: list[str]
    engine: StrictDomainCheckpointEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict domain checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictDomainCheckpointStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict domain checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictDomainCheckpointStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict domain checkpoint {code} not found")
        result = self.engine.evaluate(item)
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


def new_strict_domain_checkpoint_coordinator(
    store: StrictDomainCheckpointStore,
    clock: Clock,
    flags: Registry,
) -> StrictDomainCheckpointCoordinator:
    return StrictDomainCheckpointCoordinator(
        store=store,
        validator=default_strict_domain_checkpoint_validator(),
        clock=clock,
        journal=[],
        engine=default_strict_domain_checkpoint_engine(flags),
    )


def strict_domain_checkpoint_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def strict_domain_checkpoint_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 55577.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 55577.0:
            break
        spent += amount
        accepted += 1
    return accepted
