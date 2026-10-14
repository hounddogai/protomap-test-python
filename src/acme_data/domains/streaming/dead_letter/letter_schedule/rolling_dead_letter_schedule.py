"""Rolling dead letter schedules: the record, its validation rules, stores, calculation, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingDeadLetterScheduleStatus(StrEnum):
    """Where a rolling dead letter schedule is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RollingDeadLetterSchedule:
    """A rolling dead letter schedule. Its code is unique within a tenant."""

    code: str
    label: str
    owner_id: str
    active: bool
    accuracy: float
    freshness_hours: int
    status: RollingDeadLetterScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingDeadLetterScheduleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RollingDeadLetterScheduleStatus) -> bool:
        match self.status:
            case RollingDeadLetterScheduleStatus.PROPOSED:
                return next_ == RollingDeadLetterScheduleStatus.REJECTED
            case RollingDeadLetterScheduleStatus.APPROVED:
                return next_ == RollingDeadLetterScheduleStatus.WITHDRAWN
            case RollingDeadLetterScheduleStatus.REJECTED:
                return next_ == RollingDeadLetterScheduleStatus.WITHDRAWN
        return False

    def move_to(self, next_: RollingDeadLetterScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling dead letter schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'rolling dead letter schedule'} {self.code}"

    def effective_value(self) -> float:
        return round(float(self.freshness_hours) + self.accuracy, 2)

    def copy(self) -> RollingDeadLetterSchedule:
        return RollingDeadLetterSchedule(
            code=self.code,
            label=self.label,
            owner_id=self.owner_id,
            active=self.active,
            accuracy=self.accuracy,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_rolling_dead_letter_schedule(code: str, label: str) -> RollingDeadLetterSchedule:
    """Starts a rolling dead letter schedule in status proposed."""
    return RollingDeadLetterSchedule(
        code=code,
        label=label,
        owner_id="",
        active=False,
        accuracy=0.0,
        freshness_hours=0,
        status=RollingDeadLetterScheduleStatus.PROPOSED,
    )


class RollingDeadLetterScheduleRule(Protocol):
    """A rule a rolling dead letter schedule must pass. Check returns its problems, or none."""

    def check(self, item: RollingDeadLetterSchedule) -> list[str]: ...


@dataclass
class RollingDeadLetterScheduleActiveGuardRule:
    limit: float

    def check(self, item: RollingDeadLetterSchedule) -> list[str]:
        if item.active and item.accuracy > self.limit:
            return [f"accuracy {item.accuracy} exceeds {self.limit} while active"]
        return []


@dataclass
class RollingDeadLetterScheduleCodeLengthRule:
    max_length: int

    def check(self, item: RollingDeadLetterSchedule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingDeadLetterScheduleLabelLengthRule:
    max_length: int

    def check(self, item: RollingDeadLetterSchedule) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingDeadLetterScheduleFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: RollingDeadLetterSchedule) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingDeadLetterScheduleValidator:
    """Runs every rule of a rolling dead letter schedule."""

    rules: list[RollingDeadLetterScheduleRule]

    def validate(self, item: RollingDeadLetterSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingDeadLetterSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingDeadLetterSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_dead_letter_schedule_validator() -> RollingDeadLetterScheduleValidator:
    return RollingDeadLetterScheduleValidator(
        rules=[RollingDeadLetterScheduleActiveGuardRule(limit=3.7), RollingDeadLetterScheduleCodeLengthRule(max_length=120), RollingDeadLetterScheduleLabelLengthRule(max_length=32), RollingDeadLetterScheduleFreshnessHoursRangeRule(min=32, max=86400)],
    )


class RollingDeadLetterScheduleStore(Protocol):
    """Keeps rolling dead letter schedules by code."""

    def find(self, code: str) -> RollingDeadLetterSchedule | None: ...

    def save(self, item: RollingDeadLetterSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingDeadLetterSchedule]: ...


@dataclass
class MemoryRollingDeadLetterScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingDeadLetterSchedule]
    order: list[str]

    def find(self, code: str) -> RollingDeadLetterSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingDeadLetterSchedule) -> None:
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

    def list(self) -> list[RollingDeadLetterSchedule]:
        out: list[RollingDeadLetterSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_dead_letter_schedule_store() -> RollingDeadLetterScheduleStore:
    return MemoryRollingDeadLetterScheduleStore(items={}, order=[])


@dataclass
class CachedRollingDeadLetterScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingDeadLetterScheduleStore
    entries: dict[str, RollingDeadLetterSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingDeadLetterSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingDeadLetterSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingDeadLetterSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingDeadLetterSchedule]:
        return self.inner.list()


def new_cached_rolling_dead_letter_schedule_store(
    inner: MemoryRollingDeadLetterScheduleStore,
    ttl: int,
    clock: Clock,
) -> RollingDeadLetterScheduleStore:
    return CachedRollingDeadLetterScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingDeadLetterScheduleQuery:
    """Selects rolling dead letter schedules. Empty fields match all."""

    label: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingDeadLetterSchedule) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingDeadLetterSchedule]) -> list[RollingDeadLetterSchedule]:
        matched: list[RollingDeadLetterSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_dead_letter_schedules(
    store: RollingDeadLetterScheduleStore,
    query: RollingDeadLetterScheduleQuery,
) -> list[RollingDeadLetterSchedule]:
    return query.apply(store.list())


class RollingDeadLetterScheduleFactor(Protocol):
    """One step of the rolling dead letter schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingDeadLetterSchedule, value: float) -> float: ...


@dataclass
class RoundingRollingDeadLetterScheduleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingDeadLetterSchedule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LabelRollingDeadLetterScheduleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: RollingDeadLetterSchedule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredRollingDeadLetterScheduleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingDeadLetterSchedule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedRollingDeadLetterScheduleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingDeadLetterSchedule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentRollingDeadLetterScheduleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingDeadLetterSchedule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumRollingDeadLetterScheduleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingDeadLetterSchedule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RollingDeadLetterScheduleEngine:
    """Runs the rolling dead letter schedule steps in order and keeps a trace of each."""

    steps: list[RollingDeadLetterScheduleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RollingDeadLetterSchedule) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[RollingDeadLetterSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_rolling_dead_letter_schedule_engine(flags: Registry) -> RollingDeadLetterScheduleEngine:
    return RollingDeadLetterScheduleEngine(
        steps=[RoundingRollingDeadLetterScheduleAdjuster(step=0.5), LabelRollingDeadLetterScheduleAdjuster(factors={"online": 1.1, "east": 0.84}), TieredRollingDeadLetterScheduleAdjuster(bounds=[4240.0, 6866.0], rates=[0.8, 1.18]), FlaggedRollingDeadLetterScheduleAdjuster(flags=flags, flag="rolling-dead-letter-schedule-seasonal", percent=-3.6), PercentRollingDeadLetterScheduleAdjuster(percent=19.3), MinimumRollingDeadLetterScheduleAdjuster(minimum=31.8)],
        trace=[],
        floor=1.6,
        ceiling=55275.2,
    )


@dataclass
class RollingDeadLetterScheduleReport:
    """Totals of rolling dead letter schedules by label."""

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


def build_rolling_dead_letter_schedule_report(
    title: str,
    items: list[RollingDeadLetterSchedule],
    clock: Clock,
) -> RollingDeadLetterScheduleReport:
    groups: dict[str, list[RollingDeadLetterSchedule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollingDeadLetterSchedule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_value()), 2)
        counts[key] = len(members)
    return RollingDeadLetterScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RollingDeadLetterScheduleManager:
    """Moves rolling dead letter schedules through their life cycle and keeps a journal of what it did."""

    store: RollingDeadLetterScheduleStore
    validator: RollingDeadLetterScheduleValidator
    clock: Clock
    journal: list[str]
    engine: RollingDeadLetterScheduleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling dead letter schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingDeadLetterScheduleStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling dead letter schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingDeadLetterScheduleStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling dead letter schedule {code} not found")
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


def new_rolling_dead_letter_schedule_manager(
    store: RollingDeadLetterScheduleStore,
    clock: Clock,
    flags: Registry,
) -> RollingDeadLetterScheduleManager:
    return RollingDeadLetterScheduleManager(
        store=store,
        validator=default_rolling_dead_letter_schedule_validator(),
        clock=clock,
        journal=[],
        engine=default_rolling_dead_letter_schedule_engine(flags),
    )


def rolling_dead_letter_schedule_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_rolling_dead_letter_schedule(score: float) -> str:
    """Names the band a rolling dead letter schedule score falls in."""
    if score < 10.8:
        return "minimal"
    if score < 36.5:
        return "watch"
    if score < 72.4:
        return "medium"
    if score < 86.2:
        return "high"
    return "low"


def normalize_rolling_dead_letter_schedule_code(code: str) -> str:
    """Puts a rolling dead letter schedule code in its canonical RDLS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RDLS-"):
        return clean
    return f"RDLS-{clean.replace(' ', '-')}"
