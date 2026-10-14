"""Scheduled incident baselines: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ScheduledIncidentBaselineStatus(StrEnum):
    """Where a scheduled incident baseline is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ScheduledIncidentBaseline:
    """One scheduled incident baseline, with what the planners need to act on it."""

    code: str
    title: str
    checksum: str
    version: int
    external_ref: str
    null_ratio: float
    currency: str
    status: ScheduledIncidentBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledIncidentBaselineStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ScheduledIncidentBaselineStatus) -> bool:
        match self.status:
            case ScheduledIncidentBaselineStatus.OPEN:
                match next_:
                    case ScheduledIncidentBaselineStatus.ARCHIVED:
                        return True
                return False
            case ScheduledIncidentBaselineStatus.IN_REVIEW:
                match next_:
                    case ScheduledIncidentBaselineStatus.RESOLVED | ScheduledIncidentBaselineStatus.ARCHIVED:
                        return True
                return False
            case ScheduledIncidentBaselineStatus.RESOLVED:
                return next_ == ScheduledIncidentBaselineStatus.REOPENED
            case ScheduledIncidentBaselineStatus.REOPENED:
                return next_ == ScheduledIncidentBaselineStatus.ARCHIVED
        return False

    def move_to(self, next_: ScheduledIncidentBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled incident baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'scheduled incident baseline'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(float(self.version) + self.null_ratio, 2)

    def copy(self) -> ScheduledIncidentBaseline:
        return ScheduledIncidentBaseline(
            code=self.code,
            title=self.title,
            checksum=self.checksum,
            version=self.version,
            external_ref=self.external_ref,
            null_ratio=self.null_ratio,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_scheduled_incident_baseline(code: str, title: str) -> ScheduledIncidentBaseline:
    """Starts a scheduled incident baseline in status open."""
    return ScheduledIncidentBaseline(
        code=code,
        title=title,
        checksum="",
        version=0,
        external_ref="",
        null_ratio=0.0,
        currency="",
        status=ScheduledIncidentBaselineStatus.OPEN,
    )


class ScheduledIncidentBaselineRule(Protocol):
    """A rule a scheduled incident baseline must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledIncidentBaseline) -> list[str]: ...


@dataclass
class ScheduledIncidentBaselineNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledIncidentBaseline) -> list[str]:
        value = item.null_ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"null ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"null ratio {value} is above {self.max}")
        return problems


@dataclass
class ScheduledIncidentBaselineCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledIncidentBaseline) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledIncidentBaselineRequiredTitleRule:
    message: str

    def check(self, item: ScheduledIncidentBaseline) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledIncidentBaselineValidator:
    """Runs every rule of a scheduled incident baseline."""

    rules: list[ScheduledIncidentBaselineRule]

    def validate(self, item: ScheduledIncidentBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledIncidentBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledIncidentBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_incident_baseline_validator() -> ScheduledIncidentBaselineValidator:
    return ScheduledIncidentBaselineValidator(
        rules=[ScheduledIncidentBaselineNullRatioRangeRule(min=0.4, max=3475.1), ScheduledIncidentBaselineCodePrefixRule(prefix="X"), ScheduledIncidentBaselineRequiredTitleRule(message="scheduled incident baseline needs this field")],
    )


class ScheduledIncidentBaselineStore(Protocol):
    """Keeps scheduled incident baselines by code."""

    def find(self, code: str) -> ScheduledIncidentBaseline | None: ...

    def save(self, item: ScheduledIncidentBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledIncidentBaseline]: ...


@dataclass
class MemoryScheduledIncidentBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledIncidentBaseline]
    order: list[str]

    def find(self, code: str) -> ScheduledIncidentBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledIncidentBaseline) -> None:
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

    def list(self) -> list[ScheduledIncidentBaseline]:
        out: list[ScheduledIncidentBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_incident_baseline_store() -> ScheduledIncidentBaselineStore:
    return MemoryScheduledIncidentBaselineStore(items={}, order=[])


@dataclass
class CachedScheduledIncidentBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledIncidentBaselineStore
    entries: dict[str, ScheduledIncidentBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledIncidentBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledIncidentBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledIncidentBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledIncidentBaseline]:
        return self.inner.list()


def new_cached_scheduled_incident_baseline_store(
    inner: MemoryScheduledIncidentBaselineStore,
    ttl: int,
    clock: Clock,
) -> ScheduledIncidentBaselineStore:
    return CachedScheduledIncidentBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledIncidentBaselineQuery:
    """Selects scheduled incident baselines. Empty fields match all."""

    title: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledIncidentBaseline) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledIncidentBaseline]) -> list[ScheduledIncidentBaseline]:
        matched: list[ScheduledIncidentBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_incident_baselines(
    store: ScheduledIncidentBaselineStore,
    query: ScheduledIncidentBaselineQuery,
) -> list[ScheduledIncidentBaseline]:
    return query.apply(store.list())


class ScheduledIncidentBaselineAdjuster(Protocol):
    """One step of the scheduled incident baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledIncidentBaseline, value: float) -> float: ...


@dataclass
class MinimumScheduledIncidentBaselineAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledIncidentBaseline, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapScheduledIncidentBaselineAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledIncidentBaseline, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TitleScheduledIncidentBaselineAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ScheduledIncidentBaseline, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ScheduledIncidentBaselineEngine:
    """Runs the scheduled incident baseline steps in order and keeps a trace of each."""

    steps: list[ScheduledIncidentBaselineAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ScheduledIncidentBaseline) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledIncidentBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_scheduled_incident_baseline_engine() -> ScheduledIncidentBaselineEngine:
    return ScheduledIncidentBaselineEngine(
        steps=[MinimumScheduledIncidentBaselineAdjuster(minimum=15.5), CapScheduledIncidentBaselineAdjuster(cap=38606.0), TitleScheduledIncidentBaselineAdjuster(factors={"online": 0.88, "south": 0.96, "central": 0.87})],
        trace=[],
        floor=4.8,
        ceiling=50549.3,
    )


@dataclass
class ScheduledIncidentBaselineManager:
    """Moves scheduled incident baselines through their life cycle and keeps a journal of what it did."""

    store: ScheduledIncidentBaselineStore
    validator: ScheduledIncidentBaselineValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledIncidentBaselineEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled incident baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledIncidentBaselineStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled incident baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledIncidentBaselineStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled incident baseline {code} not found")
        result = self.engine.evaluate(item)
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


def new_scheduled_incident_baseline_manager(
    store: ScheduledIncidentBaselineStore,
    clock: Clock,
) -> ScheduledIncidentBaselineManager:
    return ScheduledIncidentBaselineManager(
        store=store,
        validator=default_scheduled_incident_baseline_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_incident_baseline_engine(),
    )


def probe_scheduled_incident_baseline() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-incident-baseline")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def scheduled_incident_baseline_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_scheduled_incident_baseline(score: float) -> str:
    """Names the band a scheduled incident baseline score falls in."""
    if score < 2.1:
        return "high"
    if score < 30.2:
        return "low"
    if score < 55.5:
        return "minimal"
    return "critical"


def scheduled_incident_baseline_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 45582.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 45582.0:
            break
        spent += amount
        accepted += 1
    return accepted
