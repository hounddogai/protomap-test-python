"""Rolling consent scores: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingConsentScoreStatus(StrEnum):
    """Where a rolling consent score is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RollingConsentScore:
    """A rolling consent score. Its code is unique within a tenant."""

    code: str
    label: str
    cost: float
    feature_name: str
    budget: float
    priority: int
    status: RollingConsentScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingConsentScoreStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RollingConsentScoreStatus) -> bool:
        match self.status:
            case RollingConsentScoreStatus.NEW:
                return next_ == RollingConsentScoreStatus.QUEUED
            case RollingConsentScoreStatus.QUEUED:
                match next_:
                    case RollingConsentScoreStatus.RUNNING:
                        return True
                return False
            case RollingConsentScoreStatus.RUNNING:
                match next_:
                    case RollingConsentScoreStatus.DONE | RollingConsentScoreStatus.FAILED:
                        return True
                return False
            case RollingConsentScoreStatus.DONE:
                match next_:
                    case RollingConsentScoreStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingConsentScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling consent score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def adjusted_value(self) -> float:
        return round(float(self.priority) * self.cost, 2)

    def copy(self) -> RollingConsentScore:
        return RollingConsentScore(
            code=self.code,
            label=self.label,
            cost=self.cost,
            feature_name=self.feature_name,
            budget=self.budget,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_rolling_consent_score(code: str, label: str) -> RollingConsentScore:
    """Starts a rolling consent score in status new."""
    return RollingConsentScore(
        code=code,
        label=label,
        cost=0.0,
        feature_name="",
        budget=0.0,
        priority=0,
        status=RollingConsentScoreStatus.NEW,
    )


class RollingConsentScoreRule(Protocol):
    """A rule a rolling consent score must pass. Check returns its problems, or none."""

    def check(self, item: RollingConsentScore) -> list[str]: ...


@dataclass
class RollingConsentScoreFeatureNameLengthRule:
    max_length: int

    def check(self, item: RollingConsentScore) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingConsentScorePriorityRangeRule:
    min: int
    max: int

    def check(self, item: RollingConsentScore) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingConsentScoreLabelLengthRule:
    max_length: int

    def check(self, item: RollingConsentScore) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingConsentScoreBudgetRangeRule:
    min: float
    max: float

    def check(self, item: RollingConsentScore) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingConsentScoreCodeLengthRule:
    max_length: int

    def check(self, item: RollingConsentScore) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingConsentScoreValidator:
    """Runs every rule of a rolling consent score."""

    rules: list[RollingConsentScoreRule]

    def validate(self, item: RollingConsentScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingConsentScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingConsentScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_consent_score_validator() -> RollingConsentScoreValidator:
    return RollingConsentScoreValidator(
        rules=[RollingConsentScoreFeatureNameLengthRule(max_length=16), RollingConsentScorePriorityRangeRule(min=16, max=32), RollingConsentScoreLabelLengthRule(max_length=16), RollingConsentScoreBudgetRangeRule(min=4.5, max=244.1), RollingConsentScoreCodeLengthRule(max_length=3600)],
    )


class RollingConsentScoreStore(Protocol):
    """Keeps rolling consent scores by code."""

    def find(self, code: str) -> RollingConsentScore | None: ...

    def save(self, item: RollingConsentScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingConsentScore]: ...


@dataclass
class MemoryRollingConsentScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingConsentScore]
    order: list[str]

    def find(self, code: str) -> RollingConsentScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingConsentScore) -> None:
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

    def list(self) -> list[RollingConsentScore]:
        out: list[RollingConsentScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_consent_score_store() -> RollingConsentScoreStore:
    return MemoryRollingConsentScoreStore(items={}, order=[])


@dataclass
class CachedRollingConsentScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingConsentScoreStore
    entries: dict[str, RollingConsentScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingConsentScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingConsentScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingConsentScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingConsentScore]:
        return self.inner.list()


def new_cached_rolling_consent_score_store(
    inner: MemoryRollingConsentScoreStore,
    ttl: int,
    clock: Clock,
) -> RollingConsentScoreStore:
    return CachedRollingConsentScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingConsentScoreQuery:
    """Selects rolling consent scores. Empty fields match all."""

    label: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingConsentScore) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingConsentScore]) -> list[RollingConsentScore]:
        matched: list[RollingConsentScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_consent_scores(
    store: RollingConsentScoreStore,
    query: RollingConsentScoreQuery,
) -> list[RollingConsentScore]:
    return query.apply(store.list())


class RollingConsentScoreStep(Protocol):
    """One step of the rolling consent score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingConsentScore, value: float) -> float: ...


@dataclass
class MinimumRollingConsentScoreAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingConsentScore, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedRollingConsentScoreAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingConsentScore, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelRollingConsentScoreAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: RollingConsentScore, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapRollingConsentScoreAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingConsentScore, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingRollingConsentScoreAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingConsentScore, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RollingConsentScoreEngine:
    """Runs the rolling consent score steps in order and keeps a trace of each."""

    steps: list[RollingConsentScoreStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RollingConsentScore) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingConsentScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_rolling_consent_score_engine(flags: Registry) -> RollingConsentScoreEngine:
    return RollingConsentScoreEngine(
        steps=[MinimumRollingConsentScoreAdjuster(minimum=14.1), FlaggedRollingConsentScoreAdjuster(flags=flags, flag="rolling-consent-score-batched", percent=6.7), LabelRollingConsentScoreAdjuster(factors={"west": 1.25, "east": 1.4, "online": 0.88}), CapRollingConsentScoreAdjuster(cap=2730.0), RoundingRollingConsentScoreAdjuster(step=1.0)],
        trace=[],
        floor=2.6,
        ceiling=23616.1,
    )


@dataclass
class RollingConsentScoreReport:
    """Totals of rolling consent scores by label."""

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


def build_rolling_consent_score_report(
    title: str,
    items: list[RollingConsentScore],
    clock: Clock,
) -> RollingConsentScoreReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return RollingConsentScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RollingConsentScoreManager:
    """Moves rolling consent scores through their life cycle and keeps a journal of what it did."""

    store: RollingConsentScoreStore
    validator: RollingConsentScoreValidator
    clock: Clock
    journal: list[str]
    engine: RollingConsentScoreEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling consent score {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingConsentScoreStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling consent score {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingConsentScoreStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling consent score {code} not found")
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


def new_rolling_consent_score_manager(
    store: RollingConsentScoreStore,
    clock: Clock,
    flags: Registry,
) -> RollingConsentScoreManager:
    return RollingConsentScoreManager(
        store=store,
        validator=default_rolling_consent_score_validator(),
        clock=clock,
        journal=[],
        engine=default_rolling_consent_score_engine(flags),
    )


def rolling_consent_score_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def normalize_rolling_consent_score_code(code: str) -> str:
    """Puts a rolling consent score code in its canonical RCS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RCS-"):
        return clean
    return f"RCS-{clean.replace(' ', '-')}"
