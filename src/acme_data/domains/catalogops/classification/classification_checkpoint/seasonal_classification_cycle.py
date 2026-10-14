"""Seasonal classification cycles: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalClassificationCycleStatus(StrEnum):
    """Where a seasonal classification cycle is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class SeasonalClassificationCycle:
    """One seasonal classification cycle, with what the planners need to act on it."""

    code: str
    label: str
    duration_minutes: int
    tags: list[str]
    rate: float
    score: float
    discount: float
    priority: int
    status: SeasonalClassificationCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalClassificationCycleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: SeasonalClassificationCycleStatus) -> bool:
        match self.status:
            case SeasonalClassificationCycleStatus.REQUESTED:
                return next_ == SeasonalClassificationCycleStatus.REVOKED or next_ == SeasonalClassificationCycleStatus.EXPIRED
            case SeasonalClassificationCycleStatus.GRANTED:
                return next_ == SeasonalClassificationCycleStatus.REVOKED or next_ == SeasonalClassificationCycleStatus.EXPIRED
            case SeasonalClassificationCycleStatus.REVOKED:
                match next_:
                    case SeasonalClassificationCycleStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalClassificationCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal classification cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_volume(self) -> float:
        return round(float(self.duration_minutes) + self.rate, 2)

    def copy(self) -> SeasonalClassificationCycle:
        return SeasonalClassificationCycle(
            code=self.code,
            label=self.label,
            duration_minutes=self.duration_minutes,
            tags=self.tags,
            rate=self.rate,
            score=self.score,
            discount=self.discount,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_seasonal_classification_cycle(code: str, label: str) -> SeasonalClassificationCycle:
    """Starts a seasonal classification cycle in status requested."""
    return SeasonalClassificationCycle(
        code=code,
        label=label,
        duration_minutes=0,
        tags=[],
        rate=0.0,
        score=0.0,
        discount=0.0,
        priority=0,
        status=SeasonalClassificationCycleStatus.REQUESTED,
    )


class SeasonalClassificationCycleRule(Protocol):
    """A rule a seasonal classification cycle must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalClassificationCycle) -> list[str]: ...


@dataclass
class SeasonalClassificationCycleRequiredCodeRule:
    message: str

    def check(self, item: SeasonalClassificationCycle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalClassificationCycleRateRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalClassificationCycle) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalClassificationCycleScoreRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalClassificationCycle) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalClassificationCycleCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalClassificationCycle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalClassificationCycleCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalClassificationCycle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalClassificationCycleValidator:
    """Runs every rule of a seasonal classification cycle."""

    rules: list[SeasonalClassificationCycleRule]

    def validate(self, item: SeasonalClassificationCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalClassificationCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalClassificationCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_classification_cycle_validator() -> SeasonalClassificationCycleValidator:
    return SeasonalClassificationCycleValidator(
        rules=[SeasonalClassificationCycleRequiredCodeRule(message="seasonal classification cycle needs this field"), SeasonalClassificationCycleRateRangeRule(min=9.6, max=3031.5), SeasonalClassificationCycleScoreRangeRule(min=10.0, max=3613.0), SeasonalClassificationCycleCodeLengthRule(max_length=255), SeasonalClassificationCycleCodePrefixRule(prefix="X")],
    )


class SeasonalClassificationCycleStore(Protocol):
    """Keeps seasonal classification cycles by code."""

    def find(self, code: str) -> SeasonalClassificationCycle | None: ...

    def save(self, item: SeasonalClassificationCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalClassificationCycle]: ...


@dataclass
class MemorySeasonalClassificationCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalClassificationCycle]
    order: list[str]

    def find(self, code: str) -> SeasonalClassificationCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalClassificationCycle) -> None:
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

    def list(self) -> list[SeasonalClassificationCycle]:
        out: list[SeasonalClassificationCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_classification_cycle_store() -> SeasonalClassificationCycleStore:
    return MemorySeasonalClassificationCycleStore(items={}, order=[])


@dataclass
class CachedSeasonalClassificationCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalClassificationCycleStore
    entries: dict[str, SeasonalClassificationCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalClassificationCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalClassificationCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalClassificationCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalClassificationCycle]:
        return self.inner.list()


def new_cached_seasonal_classification_cycle_store(
    inner: MemorySeasonalClassificationCycleStore,
    ttl: int,
    clock: Clock,
) -> SeasonalClassificationCycleStore:
    return CachedSeasonalClassificationCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalClassificationCycleQuery:
    """Selects seasonal classification cycles. Empty fields match all."""

    label: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalClassificationCycle) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalClassificationCycle]) -> list[SeasonalClassificationCycle]:
        matched: list[SeasonalClassificationCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_classification_cycles(
    store: SeasonalClassificationCycleStore,
    query: SeasonalClassificationCycleQuery,
) -> list[SeasonalClassificationCycle]:
    return query.apply(store.list())


class SeasonalClassificationCycleStep(Protocol):
    """One step of the seasonal classification cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalClassificationCycle, value: float) -> float: ...


@dataclass
class PercentSeasonalClassificationCycleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalClassificationCycle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedSeasonalClassificationCycleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalClassificationCycle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelSeasonalClassificationCycleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: SeasonalClassificationCycle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapSeasonalClassificationCycleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalClassificationCycle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumSeasonalClassificationCycleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalClassificationCycle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SeasonalClassificationCyclePriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: SeasonalClassificationCycle, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class SeasonalClassificationCycleEngine:
    """Runs the seasonal classification cycle steps in order and keeps a trace of each."""

    steps: list[SeasonalClassificationCycleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SeasonalClassificationCycle) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalClassificationCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_seasonal_classification_cycle_engine(flags: Registry) -> SeasonalClassificationCycleEngine:
    return SeasonalClassificationCycleEngine(
        steps=[PercentSeasonalClassificationCycleAdjuster(percent=8.4), FlaggedSeasonalClassificationCycleAdjuster(flags=flags, flag="seasonal-classification-cycle-seasonal", percent=4.7), LabelSeasonalClassificationCycleAdjuster(factors={"east": 0.93, "central": 0.71, "online": 1.27}), CapSeasonalClassificationCycleAdjuster(cap=8917.0), MinimumSeasonalClassificationCycleAdjuster(minimum=21.4), SeasonalClassificationCyclePriorityOffsetAdjuster(weight=0.2)],
        trace=[],
        floor=1.6,
        ceiling=88343.6,
    )


@dataclass
class SeasonalClassificationCycleView:
    """How screens and exports show a seasonal classification cycle."""

    code_text: str
    label: str
    duration_minutes: str
    rate_text: str
    score: str
    discount_text: str
    priority_text: str
    status_label: str


def to_seasonal_classification_cycle_view(item: SeasonalClassificationCycle) -> SeasonalClassificationCycleView:
    return SeasonalClassificationCycleView(
        code_text=item.code,
        label=item.label,
        duration_minutes=str(item.duration_minutes),
        rate_text=format(item.rate, ".2f"),
        score=format(item.score, ".2f"),
        discount_text=format(item.discount, ".2f"),
        priority_text=str(item.priority),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_classification_cycle_views(
    items: list[SeasonalClassificationCycle],
) -> list[SeasonalClassificationCycleView]:
    views: list[SeasonalClassificationCycleView] = []
    for item in items:
        views.append(to_seasonal_classification_cycle_view(item))
    return views


def sum_seasonal_classification_cycle_view(view: SeasonalClassificationCycleView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_rate = float(view.rate_text)
    parsed_score = float(view.score)
    return float(parsed_duration_minutes) + parsed_rate + parsed_score


@dataclass
class SeasonalClassificationCycleReport:
    """Totals of seasonal classification cycles by label."""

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


def build_seasonal_classification_cycle_report(
    title: str,
    items: list[SeasonalClassificationCycle],
    clock: Clock,
) -> SeasonalClassificationCycleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_volume()
        counts[key] = counts.get(key, 0) + 1
    return SeasonalClassificationCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SeasonalClassificationCycleWorkflow:
    """Moves seasonal classification cycles through their life cycle and keeps a journal of what it did."""

    store: SeasonalClassificationCycleStore
    validator: SeasonalClassificationCycleValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalClassificationCycleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal classification cycle {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalClassificationCycleStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal classification cycle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalClassificationCycleStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal classification cycle {code} not found")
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


def new_seasonal_classification_cycle_workflow(
    store: SeasonalClassificationCycleStore,
    clock: Clock,
    flags: Registry,
) -> SeasonalClassificationCycleWorkflow:
    return SeasonalClassificationCycleWorkflow(
        store=store,
        validator=default_seasonal_classification_cycle_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_classification_cycle_engine(flags),
    )


def probe_seasonal_classification_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-classification-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def seasonal_classification_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 67210.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 67210.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_seasonal_classification_cycle(score: float) -> str:
    """Names the band a seasonal classification cycle score falls in."""
    if score < 11.3:
        return "watch"
    if score < 20.6:
        return "ok"
    if score < 70.7:
        return "medium"
    if score < 87.4:
        return "critical"
    return "high"
