"""Adaptive dead letter schedules: the record, its validation rules, stores, calculation, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.consumer_lag.lag_draft.primary_consumer_lag_template import (
    PrimaryConsumerLagTemplate,
)
from acme_data.domains.streaming.consumer_lag.lag_draft.regional_consumer_lag_request import (
    classify_regional_consumer_lag_request,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AdaptiveDeadLetterScheduleStatus(StrEnum):
    """Where a adaptive dead letter schedule is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class AdaptiveDeadLetterSchedule:
    """A adaptive dead letter schedule. Its code is unique within a tenant."""

    code: str
    name: str
    batch_size: int
    feature_name: str
    minimum: float
    ratio: float
    model_id: str
    approved: bool
    notes: str
    external_ref: str
    status: AdaptiveDeadLetterScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveDeadLetterScheduleStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveDeadLetterScheduleStatus) -> bool:
        match self.status:
            case AdaptiveDeadLetterScheduleStatus.DRAFT:
                return next_ == AdaptiveDeadLetterScheduleStatus.PENDING or next_ == AdaptiveDeadLetterScheduleStatus.SUSPENDED
            case AdaptiveDeadLetterScheduleStatus.PENDING:
                return next_ == AdaptiveDeadLetterScheduleStatus.SUSPENDED
            case AdaptiveDeadLetterScheduleStatus.ACTIVE:
                match next_:
                    case AdaptiveDeadLetterScheduleStatus.CLOSED:
                        return True
                return False
            case AdaptiveDeadLetterScheduleStatus.SUSPENDED:
                return next_ == AdaptiveDeadLetterScheduleStatus.CLOSED
        return False

    def move_to(self, next_: AdaptiveDeadLetterScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive dead letter schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'adaptive dead letter schedule'} {self.code}"

    def net_load(self) -> float:
        return round(self.ratio - self.minimum, 2)

    def copy(self) -> AdaptiveDeadLetterSchedule:
        return AdaptiveDeadLetterSchedule(
            code=self.code,
            name=self.name,
            batch_size=self.batch_size,
            feature_name=self.feature_name,
            minimum=self.minimum,
            ratio=self.ratio,
            model_id=self.model_id,
            approved=self.approved,
            notes=self.notes,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_adaptive_dead_letter_schedule(code: str, name: str) -> AdaptiveDeadLetterSchedule:
    """Starts a adaptive dead letter schedule in status draft."""
    return AdaptiveDeadLetterSchedule(
        code=code,
        name=name,
        batch_size=0,
        feature_name="",
        minimum=0.0,
        ratio=0.0,
        model_id="",
        approved=False,
        notes="",
        external_ref="",
        status=AdaptiveDeadLetterScheduleStatus.DRAFT,
    )


class AdaptiveDeadLetterScheduleRule(Protocol):
    """A rule a adaptive dead letter schedule must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveDeadLetterSchedule) -> list[str]: ...


@dataclass
class AdaptiveDeadLetterScheduleRatioRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveDeadLetterSchedule) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveDeadLetterScheduleBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveDeadLetterSchedule) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveDeadLetterScheduleCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveDeadLetterSchedule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveDeadLetterScheduleValidator:
    """Runs every rule of a adaptive dead letter schedule."""

    rules: list[AdaptiveDeadLetterScheduleRule]

    def validate(self, item: AdaptiveDeadLetterSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveDeadLetterSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveDeadLetterSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_dead_letter_schedule_validator() -> AdaptiveDeadLetterScheduleValidator:
    return AdaptiveDeadLetterScheduleValidator(
        rules=[AdaptiveDeadLetterScheduleRatioRangeRule(min=6.9, max=1670.2), AdaptiveDeadLetterScheduleBatchSizeRangeRule(min=120, max=255), AdaptiveDeadLetterScheduleCodePrefixRule(prefix="X")],
    )


class AdaptiveDeadLetterScheduleStore(Protocol):
    """Keeps adaptive dead letter schedules by code."""

    def find(self, code: str) -> AdaptiveDeadLetterSchedule | None: ...

    def save(self, item: AdaptiveDeadLetterSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveDeadLetterSchedule]: ...


@dataclass
class MemoryAdaptiveDeadLetterScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveDeadLetterSchedule]
    order: list[str]

    def find(self, code: str) -> AdaptiveDeadLetterSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveDeadLetterSchedule) -> None:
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

    def list(self) -> list[AdaptiveDeadLetterSchedule]:
        out: list[AdaptiveDeadLetterSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_dead_letter_schedule_store() -> AdaptiveDeadLetterScheduleStore:
    return MemoryAdaptiveDeadLetterScheduleStore(items={}, order=[])


@dataclass
class CachedAdaptiveDeadLetterScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveDeadLetterScheduleStore
    entries: dict[str, AdaptiveDeadLetterSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveDeadLetterSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveDeadLetterSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveDeadLetterSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveDeadLetterSchedule]:
        return self.inner.list()


def new_cached_adaptive_dead_letter_schedule_store(
    inner: MemoryAdaptiveDeadLetterScheduleStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveDeadLetterScheduleStore:
    return CachedAdaptiveDeadLetterScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveDeadLetterScheduleQuery:
    """Selects adaptive dead letter schedules. Empty fields match all."""

    name: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveDeadLetterSchedule) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveDeadLetterSchedule]) -> list[AdaptiveDeadLetterSchedule]:
        matched: list[AdaptiveDeadLetterSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_dead_letter_schedules(
    store: AdaptiveDeadLetterScheduleStore,
    query: AdaptiveDeadLetterScheduleQuery,
) -> list[AdaptiveDeadLetterSchedule]:
    return query.apply(store.list())


class AdaptiveDeadLetterScheduleFactor(Protocol):
    """One step of the adaptive dead letter schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveDeadLetterSchedule, value: float) -> float: ...


@dataclass
class NameAdaptiveDeadLetterScheduleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: AdaptiveDeadLetterSchedule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingAdaptiveDeadLetterScheduleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveDeadLetterSchedule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedAdaptiveDeadLetterScheduleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveDeadLetterSchedule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveDeadLetterScheduleEngine:
    """Runs the adaptive dead letter schedule steps in order and keeps a trace of each."""

    steps: list[AdaptiveDeadLetterScheduleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: AdaptiveDeadLetterSchedule) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveDeadLetterSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_adaptive_dead_letter_schedule_engine(flags: Registry) -> AdaptiveDeadLetterScheduleEngine:
    return AdaptiveDeadLetterScheduleEngine(
        steps=[NameAdaptiveDeadLetterScheduleAdjuster(factors={"west": 0.82, "central": 0.88}), RoundingAdaptiveDeadLetterScheduleAdjuster(step=0.1), FlaggedAdaptiveDeadLetterScheduleAdjuster(flags=flags, flag="adaptive-dead-letter-schedule-rolling", percent=6.7)],
        trace=[],
        floor=4.2,
        ceiling=64613.8,
    )


@dataclass
class AdaptiveDeadLetterScheduleReport:
    """Totals of adaptive dead letter schedules by name."""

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


def build_adaptive_dead_letter_schedule_report(
    title: str,
    items: list[AdaptiveDeadLetterSchedule],
    clock: Clock,
) -> AdaptiveDeadLetterScheduleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_load()
        counts[key] = counts.get(key, 0) + 1
    return AdaptiveDeadLetterScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AdaptiveDeadLetterScheduleDesk:
    """Moves adaptive dead letter schedules through their life cycle and keeps a journal of what it did."""

    store: AdaptiveDeadLetterScheduleStore
    validator: AdaptiveDeadLetterScheduleValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveDeadLetterScheduleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive dead letter schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveDeadLetterScheduleStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive dead letter schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveDeadLetterScheduleStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive dead letter schedule {code} not found")
        result = self.engine.evaluate(item)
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


def new_adaptive_dead_letter_schedule_desk(
    store: AdaptiveDeadLetterScheduleStore,
    clock: Clock,
    flags: Registry,
) -> AdaptiveDeadLetterScheduleDesk:
    return AdaptiveDeadLetterScheduleDesk(
        store=store,
        validator=default_adaptive_dead_letter_schedule_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_dead_letter_schedule_engine(flags),
    )


def merge_adaptive_dead_letter_schedule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_adaptive_dead_letter_schedule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-dead-letter-schedule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def adaptive_dead_letter_schedule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def summarize_primary_consumer_lag_templates_for_schedule(
    items: list[PrimaryConsumerLagTemplate],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_adaptive_dead_letter_schedules_from_template(
    items: list[PrimaryConsumerLagTemplate],
) -> list[AdaptiveDeadLetterSchedule]:
    out: list[AdaptiveDeadLetterSchedule] = []
    for item in items:
        derived = new_adaptive_dead_letter_schedule(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def plan_adaptive_dead_letter_schedule(item: AdaptiveDeadLetterSchedule) -> str:
    return classify_regional_consumer_lag_request(item.net_load())
