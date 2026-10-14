"""Seasonal purpose schedules: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SeasonalPurposeScheduleStatus(StrEnum):
    """Where a seasonal purpose schedule is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class SeasonalPurposeSchedule:
    """The record of a seasonal purpose schedule and its current status."""

    code: str
    name: str
    freshness_hours: int
    limit: int
    retries: int
    batch_size: int
    visible: bool
    status: SeasonalPurposeScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalPurposeScheduleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: SeasonalPurposeScheduleStatus) -> bool:
        match self.status:
            case SeasonalPurposeScheduleStatus.IDLE:
                return next_ == SeasonalPurposeScheduleStatus.WARMING or next_ == SeasonalPurposeScheduleStatus.STOPPED
            case SeasonalPurposeScheduleStatus.WARMING:
                return next_ == SeasonalPurposeScheduleStatus.READY or next_ == SeasonalPurposeScheduleStatus.DRAINING
            case SeasonalPurposeScheduleStatus.READY:
                return next_ == SeasonalPurposeScheduleStatus.DRAINING
            case SeasonalPurposeScheduleStatus.DRAINING:
                match next_:
                    case SeasonalPurposeScheduleStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalPurposeScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal purpose schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'seasonal purpose schedule'} {self.code}"

    def net_volume(self) -> float:
        return round(float(self.freshness_hours) + float(self.batch_size), 2)

    def copy(self) -> SeasonalPurposeSchedule:
        return SeasonalPurposeSchedule(
            code=self.code,
            name=self.name,
            freshness_hours=self.freshness_hours,
            limit=self.limit,
            retries=self.retries,
            batch_size=self.batch_size,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_seasonal_purpose_schedule(code: str, name: str) -> SeasonalPurposeSchedule:
    """Starts a seasonal purpose schedule in status idle."""
    return SeasonalPurposeSchedule(
        code=code,
        name=name,
        freshness_hours=0,
        limit=0,
        retries=0,
        batch_size=0,
        visible=False,
        status=SeasonalPurposeScheduleStatus.IDLE,
    )


class SeasonalPurposeScheduleRule(Protocol):
    """A rule a seasonal purpose schedule must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalPurposeSchedule) -> list[str]: ...


@dataclass
class SeasonalPurposeScheduleFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalPurposeSchedule) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class SeasonalPurposeScheduleVisibleGuardRule:
    limit: int

    def check(self, item: SeasonalPurposeSchedule) -> list[str]:
        if item.visible and item.freshness_hours > self.limit:
            return [f"freshness hours {item.freshness_hours} exceeds {self.limit} while visible"]
        return []


@dataclass
class SeasonalPurposeScheduleNameLengthRule:
    max_length: int

    def check(self, item: SeasonalPurposeSchedule) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalPurposeScheduleCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalPurposeSchedule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalPurposeScheduleRequiredCodeRule:
    message: str

    def check(self, item: SeasonalPurposeSchedule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalPurposeScheduleValidator:
    """Runs every rule of a seasonal purpose schedule."""

    rules: list[SeasonalPurposeScheduleRule]

    def validate(self, item: SeasonalPurposeSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalPurposeSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalPurposeSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_purpose_schedule_validator() -> SeasonalPurposeScheduleValidator:
    return SeasonalPurposeScheduleValidator(
        rules=[SeasonalPurposeScheduleFreshnessHoursRangeRule(min=64, max=64), SeasonalPurposeScheduleVisibleGuardRule(limit=80), SeasonalPurposeScheduleNameLengthRule(max_length=86400), SeasonalPurposeScheduleCodePrefixRule(prefix="ACM"), SeasonalPurposeScheduleRequiredCodeRule(message="seasonal purpose schedule needs a value")],
    )


class SeasonalPurposeScheduleStore(Protocol):
    """Keeps seasonal purpose schedules by code."""

    def find(self, code: str) -> SeasonalPurposeSchedule | None: ...

    def save(self, item: SeasonalPurposeSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalPurposeSchedule]: ...


@dataclass
class MemorySeasonalPurposeScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalPurposeSchedule]
    order: list[str]

    def find(self, code: str) -> SeasonalPurposeSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalPurposeSchedule) -> None:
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

    def list(self) -> list[SeasonalPurposeSchedule]:
        out: list[SeasonalPurposeSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_purpose_schedule_store() -> SeasonalPurposeScheduleStore:
    return MemorySeasonalPurposeScheduleStore(items={}, order=[])


@dataclass
class CachedSeasonalPurposeScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalPurposeScheduleStore
    entries: dict[str, SeasonalPurposeSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalPurposeSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalPurposeSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalPurposeSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalPurposeSchedule]:
        return self.inner.list()


def new_cached_seasonal_purpose_schedule_store(
    inner: MemorySeasonalPurposeScheduleStore,
    ttl: int,
    clock: Clock,
) -> SeasonalPurposeScheduleStore:
    return CachedSeasonalPurposeScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalPurposeScheduleQuery:
    """Selects seasonal purpose schedules. Empty fields match all."""

    name: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalPurposeSchedule) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalPurposeSchedule]) -> list[SeasonalPurposeSchedule]:
        matched: list[SeasonalPurposeSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_purpose_schedules(
    store: SeasonalPurposeScheduleStore,
    query: SeasonalPurposeScheduleQuery,
) -> list[SeasonalPurposeSchedule]:
    return query.apply(store.list())


class SeasonalPurposeScheduleFactor(Protocol):
    """One step of the seasonal purpose schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalPurposeSchedule, value: float) -> float: ...


@dataclass
class NameSeasonalPurposeScheduleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: SeasonalPurposeSchedule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapSeasonalPurposeScheduleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalPurposeSchedule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentSeasonalPurposeScheduleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalPurposeSchedule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalPurposeScheduleRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: SeasonalPurposeSchedule, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class TieredSeasonalPurposeScheduleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalPurposeSchedule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingSeasonalPurposeScheduleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalPurposeSchedule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SeasonalPurposeScheduleEngine:
    """Runs the seasonal purpose schedule steps in order and keeps a trace of each."""

    steps: list[SeasonalPurposeScheduleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SeasonalPurposeSchedule) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[SeasonalPurposeSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_seasonal_purpose_schedule_engine() -> SeasonalPurposeScheduleEngine:
    return SeasonalPurposeScheduleEngine(
        steps=[NameSeasonalPurposeScheduleAdjuster(factors={"central": 0.91}), CapSeasonalPurposeScheduleAdjuster(cap=45522.0), PercentSeasonalPurposeScheduleAdjuster(percent=-8.6), SeasonalPurposeScheduleRetriesOffsetAdjuster(weight=0.65), TieredSeasonalPurposeScheduleAdjuster(bounds=[2433.0, 6487.0], rates=[1.03, 1.01]), RoundingSeasonalPurposeScheduleAdjuster(step=0.5)],
        trace=[],
        floor=4.8,
        ceiling=72657.1,
    )


@dataclass
class SeasonalPurposeScheduleView:
    """How screens and exports show a seasonal purpose schedule."""

    code: str
    name: str
    freshness_hours_text: str
    limit_text: str
    retries: str
    batch_size_text: str
    visible: str
    status_label: str


def to_seasonal_purpose_schedule_view(item: SeasonalPurposeSchedule) -> SeasonalPurposeScheduleView:
    return SeasonalPurposeScheduleView(
        code=truncate(item.code, 80),
        name=item.name,
        freshness_hours_text=str(item.freshness_hours),
        limit_text=str(item.limit),
        retries=str(item.retries),
        batch_size_text=str(item.batch_size),
        visible=f"{item.visible}",
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_purpose_schedule_views(items: list[SeasonalPurposeSchedule]) -> list[SeasonalPurposeScheduleView]:
    views: list[SeasonalPurposeScheduleView] = []
    for item in items:
        views.append(to_seasonal_purpose_schedule_view(item))
    return views


def sum_seasonal_purpose_schedule_view(view: SeasonalPurposeScheduleView) -> float:
    parsed_freshness_hours = int(view.freshness_hours_text)
    parsed_limit = int(view.limit_text)
    parsed_retries = int(view.retries)
    return float(parsed_freshness_hours) + float(parsed_limit) + float(parsed_retries)


@dataclass
class SeasonalPurposeScheduleReport:
    """Totals of seasonal purpose schedules by name."""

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


def build_seasonal_purpose_schedule_report(
    title: str,
    items: list[SeasonalPurposeSchedule],
    clock: Clock,
) -> SeasonalPurposeScheduleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_volume()
        counts[key] = counts.get(key, 0) + 1
    return SeasonalPurposeScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SeasonalPurposeScheduleWorkflow:
    """Moves seasonal purpose schedules through their life cycle and keeps a journal of what it did."""

    store: SeasonalPurposeScheduleStore
    validator: SeasonalPurposeScheduleValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalPurposeScheduleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal purpose schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalPurposeScheduleStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal purpose schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalPurposeScheduleStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal purpose schedule {code} not found")
        result = self.engine.compute(item)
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


def new_seasonal_purpose_schedule_workflow(
    store: SeasonalPurposeScheduleStore,
    clock: Clock,
) -> SeasonalPurposeScheduleWorkflow:
    return SeasonalPurposeScheduleWorkflow(
        store=store,
        validator=default_seasonal_purpose_schedule_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_purpose_schedule_engine(),
    )


def probe_seasonal_purpose_schedule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-purpose-schedule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def seasonal_purpose_schedule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 75857.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 75857.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_seasonal_purpose_schedule_code(code: str) -> str:
    """Puts a seasonal purpose schedule code in its canonical SPS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SPS-"):
        return clean
    return f"SPS-{clean.replace(' ', '-')}"
