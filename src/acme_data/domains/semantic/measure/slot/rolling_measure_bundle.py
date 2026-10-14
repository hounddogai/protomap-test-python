"""Rolling measure bundles: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingMeasureBundleStatus(StrEnum):
    """Where a rolling measure bundle is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RollingMeasureBundle:
    """A rolling measure bundle. Its code is unique within a tenant."""

    code: str
    name: str
    archived: bool
    owner_id: str
    window_days: int
    owner_team: str
    column: str
    maximum: float
    status: RollingMeasureBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingMeasureBundleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RollingMeasureBundleStatus) -> bool:
        match self.status:
            case RollingMeasureBundleStatus.CREATED:
                match next_:
                    case RollingMeasureBundleStatus.VALIDATED | RollingMeasureBundleStatus.PUBLISHED:
                        return True
                return False
            case RollingMeasureBundleStatus.VALIDATED:
                match next_:
                    case RollingMeasureBundleStatus.PUBLISHED | RollingMeasureBundleStatus.RETIRED:
                        return True
                return False
            case RollingMeasureBundleStatus.PUBLISHED:
                return next_ == RollingMeasureBundleStatus.RETIRED
        return False

    def move_to(self, next_: RollingMeasureBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling measure bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_value(self) -> float:
        return round(self.maximum + float(self.window_days), 2)

    def copy(self) -> RollingMeasureBundle:
        return RollingMeasureBundle(
            code=self.code,
            name=self.name,
            archived=self.archived,
            owner_id=self.owner_id,
            window_days=self.window_days,
            owner_team=self.owner_team,
            column=self.column,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_rolling_measure_bundle(code: str, name: str) -> RollingMeasureBundle:
    """Starts a rolling measure bundle in status created."""
    return RollingMeasureBundle(
        code=code,
        name=name,
        archived=False,
        owner_id="",
        window_days=0,
        owner_team="",
        column="",
        maximum=0.0,
        status=RollingMeasureBundleStatus.CREATED,
    )


class RollingMeasureBundleRule(Protocol):
    """A rule a rolling measure bundle must pass. Check returns its problems, or none."""

    def check(self, item: RollingMeasureBundle) -> list[str]: ...


@dataclass
class RollingMeasureBundleMaximumRangeRule:
    min: float
    max: float

    def check(self, item: RollingMeasureBundle) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingMeasureBundleOwnerTeamLengthRule:
    max_length: int

    def check(self, item: RollingMeasureBundle) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingMeasureBundleWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: RollingMeasureBundle) -> list[str]:
        value = item.window_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"window days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"window days {value} is above {self.max}")
        return problems


@dataclass
class RollingMeasureBundleOwnerIdLengthRule:
    max_length: int

    def check(self, item: RollingMeasureBundle) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingMeasureBundleValidator:
    """Runs every rule of a rolling measure bundle."""

    rules: list[RollingMeasureBundleRule]

    def validate(self, item: RollingMeasureBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingMeasureBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingMeasureBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_measure_bundle_validator() -> RollingMeasureBundleValidator:
    return RollingMeasureBundleValidator(
        rules=[RollingMeasureBundleMaximumRangeRule(min=2.9, max=4037.0), RollingMeasureBundleOwnerTeamLengthRule(max_length=120), RollingMeasureBundleWindowDaysRangeRule(min=3600, max=86400), RollingMeasureBundleOwnerIdLengthRule(max_length=80)],
    )


class RollingMeasureBundleStore(Protocol):
    """Keeps rolling measure bundles by code."""

    def find(self, code: str) -> RollingMeasureBundle | None: ...

    def save(self, item: RollingMeasureBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingMeasureBundle]: ...


@dataclass
class MemoryRollingMeasureBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingMeasureBundle]
    order: list[str]

    def find(self, code: str) -> RollingMeasureBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingMeasureBundle) -> None:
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

    def list(self) -> list[RollingMeasureBundle]:
        out: list[RollingMeasureBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_measure_bundle_store() -> RollingMeasureBundleStore:
    return MemoryRollingMeasureBundleStore(items={}, order=[])


@dataclass
class CachedRollingMeasureBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingMeasureBundleStore
    entries: dict[str, RollingMeasureBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingMeasureBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingMeasureBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingMeasureBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingMeasureBundle]:
        return self.inner.list()


def new_cached_rolling_measure_bundle_store(
    inner: MemoryRollingMeasureBundleStore,
    ttl: int,
    clock: Clock,
) -> RollingMeasureBundleStore:
    return CachedRollingMeasureBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingMeasureBundleQuery:
    """Selects rolling measure bundles. Empty fields match all."""

    owner_team: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingMeasureBundle) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingMeasureBundle]) -> list[RollingMeasureBundle]:
        matched: list[RollingMeasureBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_measure_bundles(
    store: RollingMeasureBundleStore,
    query: RollingMeasureBundleQuery,
) -> list[RollingMeasureBundle]:
    return query.apply(store.list())


class RollingMeasureBundleStep(Protocol):
    """One step of the rolling measure bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingMeasureBundle, value: float) -> float: ...


@dataclass
class PercentRollingMeasureBundleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingMeasureBundle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapRollingMeasureBundleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingMeasureBundle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredRollingMeasureBundleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingMeasureBundle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingRollingMeasureBundleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingMeasureBundle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class OwnerTeamRollingMeasureBundleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: RollingMeasureBundle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RollingMeasureBundleWindowDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus window days times {self.weight}"

    def adjust(self, item: RollingMeasureBundle, value: float) -> float:
        return value + float(item.window_days) * self.weight


@dataclass
class RollingMeasureBundleEngine:
    """Runs the rolling measure bundle steps in order and keeps a trace of each."""

    steps: list[RollingMeasureBundleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RollingMeasureBundle) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingMeasureBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_rolling_measure_bundle_engine() -> RollingMeasureBundleEngine:
    return RollingMeasureBundleEngine(
        steps=[PercentRollingMeasureBundleAdjuster(percent=16.1), CapRollingMeasureBundleAdjuster(cap=29070.0), TieredRollingMeasureBundleAdjuster(bounds=[3197.0, 3552.0], rates=[0.84, 0.96]), RoundingRollingMeasureBundleAdjuster(step=0.5), OwnerTeamRollingMeasureBundleAdjuster(factors={"central": 1.02, "north": 0.73, "online": 1.26}), RollingMeasureBundleWindowDaysOffsetAdjuster(weight=0.58)],
        trace=[],
        floor=4.8,
        ceiling=46280.0,
    )


@dataclass
class RollingMeasureBundleReport:
    """Totals of rolling measure bundles by owner team."""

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


def build_rolling_measure_bundle_report(
    title: str,
    items: list[RollingMeasureBundle],
    clock: Clock,
) -> RollingMeasureBundleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_value()
        counts[key] = counts.get(key, 0) + 1
    return RollingMeasureBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RollingMeasureBundleWorkflow:
    """Moves rolling measure bundles through their life cycle and keeps a journal of what it did."""

    store: RollingMeasureBundleStore
    validator: RollingMeasureBundleValidator
    clock: Clock
    journal: list[str]
    engine: RollingMeasureBundleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling measure bundle {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingMeasureBundleStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling measure bundle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingMeasureBundleStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling measure bundle {code} not found")
        result = self.engine.run(item)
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


def new_rolling_measure_bundle_workflow(
    store: RollingMeasureBundleStore,
    clock: Clock,
) -> RollingMeasureBundleWorkflow:
    return RollingMeasureBundleWorkflow(
        store=store,
        validator=default_rolling_measure_bundle_validator(),
        clock=clock,
        journal=[],
        engine=default_rolling_measure_bundle_engine(),
    )


def classify_rolling_measure_bundle(score: float) -> str:
    """Names the band a rolling measure bundle score falls in."""
    if score < 30.8:
        return "watch"
    if score < 39.3:
        return "ok"
    if score < 50.4:
        return "high"
    if score < 56.6:
        return "medium"
    return "critical"


def rolling_measure_bundle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600
