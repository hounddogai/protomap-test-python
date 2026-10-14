"""Regional parameter scores: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RegionalParameterScoreStatus(StrEnum):
    """Where a regional parameter score is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RegionalParameterScore:
    """The record of a regional parameter score and its current status."""

    code: str
    name: str
    summary: str
    freshness_hours: int
    cost: float
    external_ref: str
    amount: float
    contact_email: str
    sample_rate: float
    timezone: str
    status: RegionalParameterScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalParameterScoreStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RegionalParameterScoreStatus) -> bool:
        match self.status:
            case RegionalParameterScoreStatus.IDLE:
                return next_ == RegionalParameterScoreStatus.READY or next_ == RegionalParameterScoreStatus.STOPPED
            case RegionalParameterScoreStatus.WARMING:
                match next_:
                    case RegionalParameterScoreStatus.READY | RegionalParameterScoreStatus.DRAINING:
                        return True
                return False
            case RegionalParameterScoreStatus.READY:
                match next_:
                    case RegionalParameterScoreStatus.DRAINING:
                        return True
                return False
            case RegionalParameterScoreStatus.DRAINING:
                match next_:
                    case RegionalParameterScoreStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalParameterScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional parameter score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def adjusted_exposure(self) -> float:
        return round(self.amount * self.sample_rate, 2)

    def copy(self) -> RegionalParameterScore:
        return RegionalParameterScore(
            code=self.code,
            name=self.name,
            summary=self.summary,
            freshness_hours=self.freshness_hours,
            cost=self.cost,
            external_ref=self.external_ref,
            amount=self.amount,
            contact_email=self.contact_email,
            sample_rate=self.sample_rate,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_regional_parameter_score(code: str, name: str) -> RegionalParameterScore:
    """Starts a regional parameter score in status idle."""
    return RegionalParameterScore(
        code=code,
        name=name,
        summary="",
        freshness_hours=0,
        cost=0.0,
        external_ref="",
        amount=0.0,
        contact_email="",
        sample_rate=0.0,
        timezone="",
        status=RegionalParameterScoreStatus.IDLE,
    )


class RegionalParameterScoreRule(Protocol):
    """A rule a regional parameter score must pass. Check returns its problems, or none."""

    def check(self, item: RegionalParameterScore) -> list[str]: ...


@dataclass
class RegionalParameterScoreSummaryLengthRule:
    max_length: int

    def check(self, item: RegionalParameterScore) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalParameterScoreRequiredCodeRule:
    message: str

    def check(self, item: RegionalParameterScore) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalParameterScoreRequiredExternalRefRule:
    message: str

    def check(self, item: RegionalParameterScore) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalParameterScoreValidator:
    """Runs every rule of a regional parameter score."""

    rules: list[RegionalParameterScoreRule]

    def validate(self, item: RegionalParameterScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalParameterScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalParameterScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_parameter_score_validator() -> RegionalParameterScoreValidator:
    return RegionalParameterScoreValidator(
        rules=[RegionalParameterScoreSummaryLengthRule(max_length=32), RegionalParameterScoreRequiredCodeRule(message="regional parameter score needs this field"), RegionalParameterScoreRequiredExternalRefRule(message="regional parameter score needs a value")],
    )


class RegionalParameterScoreStore(Protocol):
    """Keeps regional parameter scores by code."""

    def find(self, code: str) -> RegionalParameterScore | None: ...

    def save(self, item: RegionalParameterScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalParameterScore]: ...


@dataclass
class MemoryRegionalParameterScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalParameterScore]
    order: list[str]

    def find(self, code: str) -> RegionalParameterScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalParameterScore) -> None:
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

    def list(self) -> list[RegionalParameterScore]:
        out: list[RegionalParameterScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_parameter_score_store() -> RegionalParameterScoreStore:
    return MemoryRegionalParameterScoreStore(items={}, order=[])


@dataclass
class CachedRegionalParameterScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalParameterScoreStore
    entries: dict[str, RegionalParameterScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalParameterScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalParameterScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalParameterScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalParameterScore]:
        return self.inner.list()


def new_cached_regional_parameter_score_store(
    inner: MemoryRegionalParameterScoreStore,
    ttl: int,
    clock: Clock,
) -> RegionalParameterScoreStore:
    return CachedRegionalParameterScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalParameterScoreQuery:
    """Selects regional parameter scores. Empty fields match all."""

    name: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalParameterScore) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalParameterScore]) -> list[RegionalParameterScore]:
        matched: list[RegionalParameterScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_parameter_scores(
    store: RegionalParameterScoreStore,
    query: RegionalParameterScoreQuery,
) -> list[RegionalParameterScore]:
    return query.apply(store.list())


class RegionalParameterScoreStep(Protocol):
    """One step of the regional parameter score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalParameterScore, value: float) -> float: ...


@dataclass
class MinimumRegionalParameterScoreAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalParameterScore, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentRegionalParameterScoreAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalParameterScore, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRegionalParameterScoreAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalParameterScore, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RegionalParameterScoreEngine:
    """Runs the regional parameter score steps in order and keeps a trace of each."""

    steps: list[RegionalParameterScoreStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RegionalParameterScore) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[RegionalParameterScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_regional_parameter_score_engine() -> RegionalParameterScoreEngine:
    return RegionalParameterScoreEngine(
        steps=[MinimumRegionalParameterScoreAdjuster(minimum=35.0), PercentRegionalParameterScoreAdjuster(percent=24.9), RoundingRegionalParameterScoreAdjuster(step=0.05)],
        trace=[],
        floor=2.5,
        ceiling=86218.6,
    )


@dataclass
class RegionalParameterScoreReport:
    """Totals of regional parameter scores by name."""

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


def build_regional_parameter_score_report(
    title: str,
    items: list[RegionalParameterScore],
    clock: Clock,
) -> RegionalParameterScoreReport:
    groups: dict[str, list[RegionalParameterScore]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RegionalParameterScore] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_exposure()), 2)
        counts[key] = len(members)
    return RegionalParameterScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalParameterScoreCoordinator:
    """Moves regional parameter scores through their life cycle and keeps a journal of what it did."""

    store: RegionalParameterScoreStore
    validator: RegionalParameterScoreValidator
    clock: Clock
    journal: list[str]
    engine: RegionalParameterScoreEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional parameter score {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalParameterScoreStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional parameter score {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalParameterScoreStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional parameter score {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_regional_parameter_score_coordinator(
    store: RegionalParameterScoreStore,
    clock: Clock,
) -> RegionalParameterScoreCoordinator:
    return RegionalParameterScoreCoordinator(
        store=store,
        validator=default_regional_parameter_score_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_parameter_score_engine(),
    )


def probe_regional_parameter_score() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-parameter-score")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def regional_parameter_score_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.81
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def regional_parameter_score_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
