"""Consent plans: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ConsentPlanStatus(StrEnum):
    """Where a consent plan is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ConsentPlan:
    """The record of a consent plan and its current status."""

    code: str
    title: str
    feature_name: str
    sample_rate: float
    batch_size: int
    null_ratio: float
    status: ConsentPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsentPlanStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ConsentPlanStatus) -> bool:
        match self.status:
            case ConsentPlanStatus.IDLE:
                match next_:
                    case ConsentPlanStatus.WARMING:
                        return True
                return False
            case ConsentPlanStatus.WARMING:
                return next_ == ConsentPlanStatus.DRAINING or next_ == ConsentPlanStatus.STOPPED
            case ConsentPlanStatus.READY:
                match next_:
                    case ConsentPlanStatus.DRAINING | ConsentPlanStatus.STOPPED:
                        return True
                return False
            case ConsentPlanStatus.DRAINING:
                match next_:
                    case ConsentPlanStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ConsentPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consent plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def weighted_value(self) -> float:
        return round(float(self.batch_size) + self.null_ratio, 2)

    def copy(self) -> ConsentPlan:
        return ConsentPlan(
            code=self.code,
            title=self.title,
            feature_name=self.feature_name,
            sample_rate=self.sample_rate,
            batch_size=self.batch_size,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_consent_plan(code: str, title: str) -> ConsentPlan:
    """Starts a consent plan in status idle."""
    return ConsentPlan(
        code=code,
        title=title,
        feature_name="",
        sample_rate=0.0,
        batch_size=0,
        null_ratio=0.0,
        status=ConsentPlanStatus.IDLE,
    )


class ConsentPlanRule(Protocol):
    """A rule a consent plan must pass. Check returns its problems, or none."""

    def check(self, item: ConsentPlan) -> list[str]: ...


@dataclass
class ConsentPlanRequiredTitleRule:
    message: str

    def check(self, item: ConsentPlan) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsentPlanNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: ConsentPlan) -> list[str]:
        value = item.null_ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"null ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"null ratio {value} is above {self.max}")
        return problems


@dataclass
class ConsentPlanCodeLengthRule:
    max_length: int

    def check(self, item: ConsentPlan) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsentPlanRequiredCodeRule:
    message: str

    def check(self, item: ConsentPlan) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsentPlanBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: ConsentPlan) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class ConsentPlanTitleLengthRule:
    max_length: int

    def check(self, item: ConsentPlan) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsentPlanValidator:
    """Runs every rule of a consent plan."""

    rules: list[ConsentPlanRule]

    def validate(self, item: ConsentPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConsentPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsentPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consent_plan_validator() -> ConsentPlanValidator:
    return ConsentPlanValidator(
        rules=[ConsentPlanRequiredTitleRule(message="consent plan needs a value"), ConsentPlanNullRatioRangeRule(min=1.9, max=2881.2), ConsentPlanCodeLengthRule(max_length=120), ConsentPlanRequiredCodeRule(message="consent plan needs this field"), ConsentPlanBatchSizeRangeRule(min=32, max=64), ConsentPlanTitleLengthRule(max_length=80)],
    )


class ConsentPlanStore(Protocol):
    """Keeps consent plans by code."""

    def find(self, code: str) -> ConsentPlan | None: ...

    def save(self, item: ConsentPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsentPlan]: ...


@dataclass
class MemoryConsentPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsentPlan]
    order: list[str]

    def find(self, code: str) -> ConsentPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsentPlan) -> None:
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

    def list(self) -> list[ConsentPlan]:
        out: list[ConsentPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consent_plan_store() -> ConsentPlanStore:
    return MemoryConsentPlanStore(items={}, order=[])


@dataclass
class CachedConsentPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsentPlanStore
    entries: dict[str, ConsentPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsentPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsentPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsentPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsentPlan]:
        return self.inner.list()


def new_cached_consent_plan_store(inner: MemoryConsentPlanStore, ttl: int, clock: Clock) -> ConsentPlanStore:
    return CachedConsentPlanStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConsentPlanQuery:
    """Selects consent plans. Empty fields match all."""

    title: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConsentPlan) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsentPlan]) -> list[ConsentPlan]:
        matched: list[ConsentPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consent_plans(store: ConsentPlanStore, query: ConsentPlanQuery) -> list[ConsentPlan]:
    return query.apply(store.list())


class ConsentPlanModifier(Protocol):
    """One step of the consent plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConsentPlan, value: float) -> float: ...


@dataclass
class FlaggedConsentPlanAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ConsentPlan, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentConsentPlanAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ConsentPlan, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredConsentPlanAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ConsentPlan, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TitleConsentPlanAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ConsentPlan, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ConsentPlanSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: ConsentPlan, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class ConsentPlanEngine:
    """Runs the consent plan steps in order and keeps a trace of each."""

    steps: list[ConsentPlanModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ConsentPlan) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ConsentPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_consent_plan_engine(flags: Registry) -> ConsentPlanEngine:
    return ConsentPlanEngine(
        steps=[FlaggedConsentPlanAdjuster(flags=flags, flag="consent-plan-legacy", percent=4.5), PercentConsentPlanAdjuster(percent=16.6), TieredConsentPlanAdjuster(bounds=[5888.0, 6340.0], rates=[1.08, 0.96]), TitleConsentPlanAdjuster(factors={"south": 1.2}), ConsentPlanSampleRateOffsetAdjuster(weight=0.95)],
        trace=[],
        floor=4.5,
        ceiling=99534.4,
    )


@dataclass
class ConsentPlanReport:
    """Totals of consent plans by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_consent_plan_report(title: str, items: list[ConsentPlan], clock: Clock) -> ConsentPlanReport:
    groups: dict[str, list[ConsentPlan]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ConsentPlan] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return ConsentPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ConsentPlanCoordinator:
    """Moves consent plans through their life cycle and keeps a journal of what it did."""

    store: ConsentPlanStore
    validator: ConsentPlanValidator
    clock: Clock
    journal: list[str]
    engine: ConsentPlanEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consent plan {code} not found")
        self.validator.require_valid(item)
        item.move_to(ConsentPlanStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consent plan {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ConsentPlanStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consent plan {code} not found")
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


def new_consent_plan_coordinator(store: ConsentPlanStore, clock: Clock, flags: Registry) -> ConsentPlanCoordinator:
    return ConsentPlanCoordinator(
        store=store,
        validator=default_consent_plan_validator(),
        clock=clock,
        journal=[],
        engine=default_consent_plan_engine(flags),
    )


def probe_consent_plan() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("consent-plan")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_consent_plan_code(code: str) -> str:
    """Puts a consent plan code in its canonical CP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CP-"):
        return clean
    return f"CP-{clean.replace(' ', '-')}"
