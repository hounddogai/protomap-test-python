"""Tiered query cost schedules: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TieredQueryCostScheduleStatus(StrEnum):
    """Where a tiered query cost schedule is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class TieredQueryCostSchedule:
    """A tiered query cost schedule. Its code is unique within a tenant."""

    code: str
    label: str
    partition: str
    owner_team: str
    threshold: float
    dataset_id: str
    description: str
    checksum: str
    attempts: int
    segment: str
    revision: int
    status: TieredQueryCostScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredQueryCostScheduleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: TieredQueryCostScheduleStatus) -> bool:
        match self.status:
            case TieredQueryCostScheduleStatus.REQUESTED:
                match next_:
                    case TieredQueryCostScheduleStatus.REVOKED:
                        return True
                return False
            case TieredQueryCostScheduleStatus.GRANTED:
                match next_:
                    case TieredQueryCostScheduleStatus.REVOKED | TieredQueryCostScheduleStatus.EXPIRED:
                        return True
                return False
            case TieredQueryCostScheduleStatus.REVOKED:
                return next_ == TieredQueryCostScheduleStatus.EXPIRED
        return False

    def move_to(self, next_: TieredQueryCostScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered query cost schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_value(self) -> float:
        return round(float(self.attempts) * float(self.revision), 2)

    def copy(self) -> TieredQueryCostSchedule:
        return TieredQueryCostSchedule(
            code=self.code,
            label=self.label,
            partition=self.partition,
            owner_team=self.owner_team,
            threshold=self.threshold,
            dataset_id=self.dataset_id,
            description=self.description,
            checksum=self.checksum,
            attempts=self.attempts,
            segment=self.segment,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_tiered_query_cost_schedule(code: str, label: str) -> TieredQueryCostSchedule:
    """Starts a tiered query cost schedule in status requested."""
    return TieredQueryCostSchedule(
        code=code,
        label=label,
        partition="",
        owner_team="",
        threshold=0.0,
        dataset_id="",
        description="",
        checksum="",
        attempts=0,
        segment="",
        revision=0,
        status=TieredQueryCostScheduleStatus.REQUESTED,
    )


class TieredQueryCostScheduleRule(Protocol):
    """A rule a tiered query cost schedule must pass. Check returns its problems, or none."""

    def check(self, item: TieredQueryCostSchedule) -> list[str]: ...


@dataclass
class TieredQueryCostScheduleAllowedChecksumRule:
    allowed: list[str]

    def check(self, item: TieredQueryCostSchedule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.checksum) in self.allowed:
            return [f"checksum {item.checksum} is too long"]
        return []


@dataclass
class TieredQueryCostScheduleCodePrefixRule:
    prefix: str

    def check(self, item: TieredQueryCostSchedule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredQueryCostScheduleRequiredLabelRule:
    message: str

    def check(self, item: TieredQueryCostSchedule) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredQueryCostScheduleThresholdRangeRule:
    min: float
    max: float

    def check(self, item: TieredQueryCostSchedule) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class TieredQueryCostScheduleRequiredPartitionRule:
    message: str

    def check(self, item: TieredQueryCostSchedule) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredQueryCostScheduleValidator:
    """Runs every rule of a tiered query cost schedule."""

    rules: list[TieredQueryCostScheduleRule]

    def validate(self, item: TieredQueryCostSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredQueryCostSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredQueryCostSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_query_cost_schedule_validator() -> TieredQueryCostScheduleValidator:
    return TieredQueryCostScheduleValidator(
        rules=[TieredQueryCostScheduleAllowedChecksumRule(allowed=[]), TieredQueryCostScheduleCodePrefixRule(prefix="ACM"), TieredQueryCostScheduleRequiredLabelRule(message="tiered query cost schedule needs an entry"), TieredQueryCostScheduleThresholdRangeRule(min=7.5, max=4364.4), TieredQueryCostScheduleRequiredPartitionRule(message="tiered query cost schedule needs a value")],
    )


class TieredQueryCostScheduleStore(Protocol):
    """Keeps tiered query cost schedules by code."""

    def find(self, code: str) -> TieredQueryCostSchedule | None: ...

    def save(self, item: TieredQueryCostSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredQueryCostSchedule]: ...


@dataclass
class MemoryTieredQueryCostScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredQueryCostSchedule]
    order: list[str]

    def find(self, code: str) -> TieredQueryCostSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredQueryCostSchedule) -> None:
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

    def list(self) -> list[TieredQueryCostSchedule]:
        out: list[TieredQueryCostSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_query_cost_schedule_store() -> TieredQueryCostScheduleStore:
    return MemoryTieredQueryCostScheduleStore(items={}, order=[])


@dataclass
class CachedTieredQueryCostScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredQueryCostScheduleStore
    entries: dict[str, TieredQueryCostSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredQueryCostSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredQueryCostSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredQueryCostSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredQueryCostSchedule]:
        return self.inner.list()


def new_cached_tiered_query_cost_schedule_store(
    inner: MemoryTieredQueryCostScheduleStore,
    ttl: int,
    clock: Clock,
) -> TieredQueryCostScheduleStore:
    return CachedTieredQueryCostScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredQueryCostScheduleQuery:
    """Selects tiered query cost schedules. Empty fields match all."""

    owner_team: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredQueryCostSchedule) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredQueryCostSchedule]) -> list[TieredQueryCostSchedule]:
        matched: list[TieredQueryCostSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_query_cost_schedules(
    store: TieredQueryCostScheduleStore,
    query: TieredQueryCostScheduleQuery,
) -> list[TieredQueryCostSchedule]:
    return query.apply(store.list())


class TieredQueryCostScheduleModifier(Protocol):
    """One step of the tiered query cost schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredQueryCostSchedule, value: float) -> float: ...


@dataclass
class OwnerTeamTieredQueryCostScheduleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: TieredQueryCostSchedule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredTieredQueryCostScheduleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredQueryCostSchedule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingTieredQueryCostScheduleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredQueryCostSchedule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredQueryCostScheduleEngine:
    """Runs the tiered query cost schedule steps in order and keeps a trace of each."""

    steps: list[TieredQueryCostScheduleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: TieredQueryCostSchedule) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredQueryCostSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_tiered_query_cost_schedule_engine() -> TieredQueryCostScheduleEngine:
    return TieredQueryCostScheduleEngine(
        steps=[OwnerTeamTieredQueryCostScheduleAdjuster(factors={"east": 1.04}), TieredTieredQueryCostScheduleAdjuster(bounds=[6269.0, 8774.0], rates=[0.81, 0.99]), RoundingTieredQueryCostScheduleAdjuster(step=1.0)],
        trace=[],
        floor=3.7,
        ceiling=5654.0,
    )


@dataclass
class TieredQueryCostScheduleView:
    """How screens and exports show a tiered query cost schedule."""

    code: str
    label: str
    partition: str
    owner_team_text: str
    threshold_text: str
    dataset_id: str
    description_text: str
    checksum: str
    attempts: str
    segment: str
    revision_text: str
    status_label: str


def to_tiered_query_cost_schedule_view(item: TieredQueryCostSchedule) -> TieredQueryCostScheduleView:
    return TieredQueryCostScheduleView(
        code=item.code,
        label=truncate(item.label, 64),
        partition=item.partition,
        owner_team_text=item.owner_team,
        threshold_text=format(item.threshold, ".2f"),
        dataset_id=item.dataset_id,
        description_text=item.description,
        checksum=truncate(item.checksum, 40),
        attempts=str(item.attempts),
        segment=item.segment,
        revision_text=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_query_cost_schedule_views(items: list[TieredQueryCostSchedule]) -> list[TieredQueryCostScheduleView]:
    views: list[TieredQueryCostScheduleView] = []
    for item in items:
        views.append(to_tiered_query_cost_schedule_view(item))
    return views


def sum_tiered_query_cost_schedule_view(view: TieredQueryCostScheduleView) -> float:
    parsed_threshold = float(view.threshold_text)
    parsed_attempts = int(view.attempts)
    parsed_revision = int(view.revision_text)
    return parsed_threshold + float(parsed_attempts) + float(parsed_revision)


@dataclass
class TieredQueryCostScheduleReport:
    """Totals of tiered query cost schedules by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_tiered_query_cost_schedule_report(
    title: str,
    items: list[TieredQueryCostSchedule],
    clock: Clock,
) -> TieredQueryCostScheduleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return TieredQueryCostScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TieredQueryCostScheduleDesk:
    """Moves tiered query cost schedules through their life cycle and keeps a journal of what it did."""

    store: TieredQueryCostScheduleStore
    validator: TieredQueryCostScheduleValidator
    clock: Clock
    journal: list[str]
    engine: TieredQueryCostScheduleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered query cost schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredQueryCostScheduleStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered query cost schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredQueryCostScheduleStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered query cost schedule {code} not found")
        result = self.engine.evaluate(item)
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


def new_tiered_query_cost_schedule_desk(
    store: TieredQueryCostScheduleStore,
    clock: Clock,
) -> TieredQueryCostScheduleDesk:
    return TieredQueryCostScheduleDesk(
        store=store,
        validator=default_tiered_query_cost_schedule_validator(),
        clock=clock,
        journal=[],
        engine=default_tiered_query_cost_schedule_engine(),
    )


def tiered_query_cost_schedule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.5
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_tiered_query_cost_schedule(score: float) -> str:
    """Names the band a tiered query cost schedule score falls in."""
    if score < 1.1:
        return "elevated"
    if score < 41.7:
        return "watch"
    if score < 72.8:
        return "high"
    return "minimal"
