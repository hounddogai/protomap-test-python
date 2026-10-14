"""Legacy training run scores: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyTrainingRunScoreStatus(StrEnum):
    """Where a legacy training run score is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LegacyTrainingRunScore:
    """The record of a legacy training run score and its current status."""

    code: str
    label: str
    maximum: float
    region: str
    column: str
    ends_at: int
    status: LegacyTrainingRunScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyTrainingRunScoreStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LegacyTrainingRunScoreStatus) -> bool:
        match self.status:
            case LegacyTrainingRunScoreStatus.IDLE:
                match next_:
                    case LegacyTrainingRunScoreStatus.DRAINING:
                        return True
                return False
            case LegacyTrainingRunScoreStatus.WARMING:
                return next_ == LegacyTrainingRunScoreStatus.READY or next_ == LegacyTrainingRunScoreStatus.DRAINING
            case LegacyTrainingRunScoreStatus.READY:
                match next_:
                    case LegacyTrainingRunScoreStatus.DRAINING | LegacyTrainingRunScoreStatus.STOPPED:
                        return True
                return False
            case LegacyTrainingRunScoreStatus.DRAINING:
                match next_:
                    case LegacyTrainingRunScoreStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyTrainingRunScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy training run score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def weighted_total(self) -> float:
        return round(float(self.ends_at) * self.maximum, 2)

    def copy(self) -> LegacyTrainingRunScore:
        return LegacyTrainingRunScore(
            code=self.code,
            label=self.label,
            maximum=self.maximum,
            region=self.region,
            column=self.column,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_legacy_training_run_score(code: str, label: str) -> LegacyTrainingRunScore:
    """Starts a legacy training run score in status idle."""
    return LegacyTrainingRunScore(
        code=code,
        label=label,
        maximum=0.0,
        region="",
        column="",
        ends_at=0,
        status=LegacyTrainingRunScoreStatus.IDLE,
    )


class LegacyTrainingRunScoreRule(Protocol):
    """A rule a legacy training run score must pass. Check returns its problems, or none."""

    def check(self, item: LegacyTrainingRunScore) -> list[str]: ...


@dataclass
class LegacyTrainingRunScoreCodeLengthRule:
    max_length: int

    def check(self, item: LegacyTrainingRunScore) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyTrainingRunScoreAllowedRegionRule:
    allowed: list[str]

    def check(self, item: LegacyTrainingRunScore) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.region) in self.allowed:
            return [f"region {item.region} is blocked"]
        return []


@dataclass
class LegacyTrainingRunScoreLabelLengthRule:
    max_length: int

    def check(self, item: LegacyTrainingRunScore) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyTrainingRunScoreColumnLengthRule:
    max_length: int

    def check(self, item: LegacyTrainingRunScore) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyTrainingRunScoreMaximumRangeRule:
    min: float
    max: float

    def check(self, item: LegacyTrainingRunScore) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class LegacyTrainingRunScoreRequiredRegionRule:
    message: str

    def check(self, item: LegacyTrainingRunScore) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyTrainingRunScoreValidator:
    """Runs every rule of a legacy training run score."""

    rules: list[LegacyTrainingRunScoreRule]

    def validate(self, item: LegacyTrainingRunScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyTrainingRunScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyTrainingRunScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_training_run_score_validator() -> LegacyTrainingRunScoreValidator:
    return LegacyTrainingRunScoreValidator(
        rules=[LegacyTrainingRunScoreCodeLengthRule(max_length=80), LegacyTrainingRunScoreAllowedRegionRule(allowed=[]), LegacyTrainingRunScoreLabelLengthRule(max_length=32), LegacyTrainingRunScoreColumnLengthRule(max_length=1000), LegacyTrainingRunScoreMaximumRangeRule(min=4.5, max=4606.3), LegacyTrainingRunScoreRequiredRegionRule(message="legacy training run score needs a value")],
    )


class LegacyTrainingRunScoreStore(Protocol):
    """Keeps legacy training run scores by code."""

    def find(self, code: str) -> LegacyTrainingRunScore | None: ...

    def save(self, item: LegacyTrainingRunScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyTrainingRunScore]: ...


@dataclass
class MemoryLegacyTrainingRunScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyTrainingRunScore]
    order: list[str]

    def find(self, code: str) -> LegacyTrainingRunScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyTrainingRunScore) -> None:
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

    def list(self) -> list[LegacyTrainingRunScore]:
        out: list[LegacyTrainingRunScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_training_run_score_store() -> LegacyTrainingRunScoreStore:
    return MemoryLegacyTrainingRunScoreStore(items={}, order=[])


@dataclass
class CachedLegacyTrainingRunScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyTrainingRunScoreStore
    entries: dict[str, LegacyTrainingRunScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyTrainingRunScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyTrainingRunScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyTrainingRunScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyTrainingRunScore]:
        return self.inner.list()


def new_cached_legacy_training_run_score_store(
    inner: MemoryLegacyTrainingRunScoreStore,
    ttl: int,
    clock: Clock,
) -> LegacyTrainingRunScoreStore:
    return CachedLegacyTrainingRunScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyTrainingRunScoreQuery:
    """Selects legacy training run scores. Empty fields match all."""

    region: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyTrainingRunScore) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyTrainingRunScore]) -> list[LegacyTrainingRunScore]:
        matched: list[LegacyTrainingRunScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_training_run_scores(
    store: LegacyTrainingRunScoreStore,
    query: LegacyTrainingRunScoreQuery,
) -> list[LegacyTrainingRunScore]:
    return query.apply(store.list())


class LegacyTrainingRunScoreModifier(Protocol):
    """One step of the legacy training run score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyTrainingRunScore, value: float) -> float: ...


@dataclass
class FlaggedLegacyTrainingRunScoreAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyTrainingRunScore, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionLegacyTrainingRunScoreAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: LegacyTrainingRunScore, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingLegacyTrainingRunScoreAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyTrainingRunScore, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LegacyTrainingRunScoreEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: LegacyTrainingRunScore, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class CapLegacyTrainingRunScoreAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyTrainingRunScore, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredLegacyTrainingRunScoreAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyTrainingRunScore, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LegacyTrainingRunScoreEngine:
    """Runs the legacy training run score steps in order and keeps a trace of each."""

    steps: list[LegacyTrainingRunScoreModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LegacyTrainingRunScore) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[LegacyTrainingRunScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_legacy_training_run_score_engine(flags: Registry) -> LegacyTrainingRunScoreEngine:
    return LegacyTrainingRunScoreEngine(
        steps=[FlaggedLegacyTrainingRunScoreAdjuster(flags=flags, flag="legacy-training-run-score-seasonal", percent=9.0), RegionLegacyTrainingRunScoreAdjuster(factors={"north": 0.83, "online": 1.05}), RoundingLegacyTrainingRunScoreAdjuster(step=0.1), LegacyTrainingRunScoreEndsAtOffsetAdjuster(weight=0.65), CapLegacyTrainingRunScoreAdjuster(cap=11744.0), TieredLegacyTrainingRunScoreAdjuster(bounds=[2232.0, 7674.0], rates=[0.93, 0.97])],
        trace=[],
        floor=2.3,
        ceiling=61288.5,
    )


@dataclass
class LegacyTrainingRunScoreReport:
    """Totals of legacy training run scores by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_legacy_training_run_score_report(
    title: str,
    items: list[LegacyTrainingRunScore],
    clock: Clock,
) -> LegacyTrainingRunScoreReport:
    groups: dict[str, list[LegacyTrainingRunScore]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyTrainingRunScore] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_total()), 2)
        counts[key] = len(members)
    return LegacyTrainingRunScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LegacyTrainingRunScoreWorkflow:
    """Moves legacy training run scores through their life cycle and keeps a journal of what it did."""

    store: LegacyTrainingRunScoreStore
    validator: LegacyTrainingRunScoreValidator
    clock: Clock
    journal: list[str]
    engine: LegacyTrainingRunScoreEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy training run score {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyTrainingRunScoreStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy training run score {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyTrainingRunScoreStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy training run score {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_legacy_training_run_score_workflow(
    store: LegacyTrainingRunScoreStore,
    clock: Clock,
    flags: Registry,
) -> LegacyTrainingRunScoreWorkflow:
    return LegacyTrainingRunScoreWorkflow(
        store=store,
        validator=default_legacy_training_run_score_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_training_run_score_engine(flags),
    )


def normalize_legacy_training_run_score_code(code: str) -> str:
    """Puts a legacy training run score code in its canonical LTRS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LTRS-"):
        return clean
    return f"LTRS-{clean.replace(' ', '-')}"


def legacy_training_run_score_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
