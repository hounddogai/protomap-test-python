"""Consent rollups: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ConsentRollupStatus(StrEnum):
    """Where a consent rollup is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ConsentRollup:
    """A consent rollup as the consent team keeps it."""

    code: str
    name: str
    model_id: str
    owner_team: str
    freshness_hours: int
    cost: float
    row_count: int
    status: ConsentRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsentRollupStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ConsentRollupStatus) -> bool:
        match self.status:
            case ConsentRollupStatus.IDLE:
                match next_:
                    case ConsentRollupStatus.WARMING | ConsentRollupStatus.READY:
                        return True
                return False
            case ConsentRollupStatus.WARMING:
                match next_:
                    case ConsentRollupStatus.STOPPED:
                        return True
                return False
            case ConsentRollupStatus.READY:
                return next_ == ConsentRollupStatus.DRAINING
            case ConsentRollupStatus.DRAINING:
                return next_ == ConsentRollupStatus.STOPPED
        return False

    def move_to(self, next_: ConsentRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consent rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_exposure(self) -> float:
        return round(self.cost * float(self.row_count), 2)

    def copy(self) -> ConsentRollup:
        return ConsentRollup(
            code=self.code,
            name=self.name,
            model_id=self.model_id,
            owner_team=self.owner_team,
            freshness_hours=self.freshness_hours,
            cost=self.cost,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_consent_rollup(code: str, name: str) -> ConsentRollup:
    """Starts a consent rollup in status idle."""
    return ConsentRollup(
        code=code,
        name=name,
        model_id="",
        owner_team="",
        freshness_hours=0,
        cost=0.0,
        row_count=0,
        status=ConsentRollupStatus.IDLE,
    )


class ConsentRollupRule(Protocol):
    """A rule a consent rollup must pass. Check returns its problems, or none."""

    def check(self, item: ConsentRollup) -> list[str]: ...


@dataclass
class ConsentRollupNameLengthRule:
    max_length: int

    def check(self, item: ConsentRollup) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsentRollupRequiredModelIdRule:
    message: str

    def check(self, item: ConsentRollup) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsentRollupRequiredNameRule:
    message: str

    def check(self, item: ConsentRollup) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsentRollupFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: ConsentRollup) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class ConsentRollupValidator:
    """Runs every rule of a consent rollup."""

    rules: list[ConsentRollupRule]

    def validate(self, item: ConsentRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConsentRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsentRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consent_rollup_validator() -> ConsentRollupValidator:
    return ConsentRollupValidator(
        rules=[ConsentRollupNameLengthRule(max_length=80), ConsentRollupRequiredModelIdRule(message="consent rollup needs this field"), ConsentRollupRequiredNameRule(message="consent rollup needs a value"), ConsentRollupFreshnessHoursRangeRule(min=16, max=3600)],
    )


class ConsentRollupStore(Protocol):
    """Keeps consent rollups by code."""

    def find(self, code: str) -> ConsentRollup | None: ...

    def save(self, item: ConsentRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsentRollup]: ...


@dataclass
class MemoryConsentRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsentRollup]
    order: list[str]

    def find(self, code: str) -> ConsentRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsentRollup) -> None:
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

    def list(self) -> list[ConsentRollup]:
        out: list[ConsentRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consent_rollup_store() -> ConsentRollupStore:
    return MemoryConsentRollupStore(items={}, order=[])


@dataclass
class CachedConsentRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsentRollupStore
    entries: dict[str, ConsentRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsentRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsentRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsentRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsentRollup]:
        return self.inner.list()


def new_cached_consent_rollup_store(inner: MemoryConsentRollupStore, ttl: int, clock: Clock) -> ConsentRollupStore:
    return CachedConsentRollupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConsentRollupQuery:
    """Selects consent rollups. Empty fields match all."""

    owner_team: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConsentRollup) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsentRollup]) -> list[ConsentRollup]:
        matched: list[ConsentRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consent_rollups(store: ConsentRollupStore, query: ConsentRollupQuery) -> list[ConsentRollup]:
    return query.apply(store.list())


class ConsentRollupFactor(Protocol):
    """One step of the consent rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConsentRollup, value: float) -> float: ...


@dataclass
class RoundingConsentRollupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ConsentRollup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumConsentRollupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ConsentRollup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class OwnerTeamConsentRollupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: ConsentRollup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedConsentRollupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ConsentRollup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ConsentRollupEngine:
    """Runs the consent rollup steps in order and keeps a trace of each."""

    steps: list[ConsentRollupFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ConsentRollup) -> float:
        current = item.net_exposure()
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

    def evaluate_all(self, items: list[ConsentRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_consent_rollup_engine(flags: Registry) -> ConsentRollupEngine:
    return ConsentRollupEngine(
        steps=[RoundingConsentRollupAdjuster(step=0.5), MinimumConsentRollupAdjuster(minimum=16.9), OwnerTeamConsentRollupAdjuster(factors={"retail": 0.71, "online": 1.37}), FlaggedConsentRollupAdjuster(flags=flags, flag="consent-rollup-strict", percent=-5.8)],
        trace=[],
        floor=3.4,
        ceiling=91267.9,
    )


@dataclass
class ConsentRollupView:
    """How screens and exports show a consent rollup."""

    code: str
    name: str
    model_id_text: str
    owner_team: str
    freshness_hours: str
    cost_text: str
    row_count_text: str
    status_label: str


def to_consent_rollup_view(item: ConsentRollup) -> ConsentRollupView:
    return ConsentRollupView(
        code=item.code,
        name=item.name,
        model_id_text=truncate(item.model_id, 120),
        owner_team=item.owner_team,
        freshness_hours=str(item.freshness_hours),
        cost_text=format(item.cost, ".2f"),
        row_count_text=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_consent_rollup_views(items: list[ConsentRollup]) -> list[ConsentRollupView]:
    views: list[ConsentRollupView] = []
    for item in items:
        views.append(to_consent_rollup_view(item))
    return views


def sum_consent_rollup_view(view: ConsentRollupView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_cost = float(view.cost_text)
    parsed_row_count = int(view.row_count_text)
    return float(parsed_freshness_hours) + parsed_cost + float(parsed_row_count)


@dataclass
class ConsentRollupReport:
    """Totals of consent rollups by owner team."""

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


def build_consent_rollup_report(title: str, items: list[ConsentRollup], clock: Clock) -> ConsentRollupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_exposure()
        counts[key] = counts.get(key, 0) + 1
    return ConsentRollupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ConsentRollupManager:
    """Moves consent rollups through their life cycle and keeps a journal of what it did."""

    store: ConsentRollupStore
    validator: ConsentRollupValidator
    clock: Clock
    journal: list[str]
    engine: ConsentRollupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consent rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(ConsentRollupStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consent rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ConsentRollupStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consent rollup {code} not found")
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


def new_consent_rollup_manager(store: ConsentRollupStore, clock: Clock, flags: Registry) -> ConsentRollupManager:
    return ConsentRollupManager(
        store=store,
        validator=default_consent_rollup_validator(),
        clock=clock,
        journal=[],
        engine=default_consent_rollup_engine(flags),
    )


def probe_consent_rollup() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("consent-rollup")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def consent_rollup_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.54
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
