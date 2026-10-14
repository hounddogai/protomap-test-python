"""Legacy replay preferences: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyReplayPreferenceStatus(StrEnum):
    """Where a legacy replay preference is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LegacyReplayPreference:
    """A legacy replay preference. Its code is unique within a tenant."""

    code: str
    title: str
    model_id: str
    source: str
    visible: bool
    currency: str
    score: float
    unit: str
    status: LegacyReplayPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyReplayPreferenceStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LegacyReplayPreferenceStatus) -> bool:
        match self.status:
            case LegacyReplayPreferenceStatus.PLANNED:
                match next_:
                    case LegacyReplayPreferenceStatus.COMPLETED:
                        return True
                return False
            case LegacyReplayPreferenceStatus.SCHEDULED:
                match next_:
                    case LegacyReplayPreferenceStatus.COMPLETED | LegacyReplayPreferenceStatus.CANCELLED:
                        return True
                return False
            case LegacyReplayPreferenceStatus.IN_PROGRESS:
                match next_:
                    case LegacyReplayPreferenceStatus.COMPLETED | LegacyReplayPreferenceStatus.CANCELLED:
                        return True
                return False
            case LegacyReplayPreferenceStatus.COMPLETED:
                match next_:
                    case LegacyReplayPreferenceStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyReplayPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy replay preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'legacy replay preference'} {self.code}"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> LegacyReplayPreference:
        return LegacyReplayPreference(
            code=self.code,
            title=self.title,
            model_id=self.model_id,
            source=self.source,
            visible=self.visible,
            currency=self.currency,
            score=self.score,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_legacy_replay_preference(code: str, title: str) -> LegacyReplayPreference:
    """Starts a legacy replay preference in status planned."""
    return LegacyReplayPreference(
        code=code,
        title=title,
        model_id="",
        source="",
        visible=False,
        currency="",
        score=0.0,
        unit="",
        status=LegacyReplayPreferenceStatus.PLANNED,
    )


class LegacyReplayPreferenceRule(Protocol):
    """A rule a legacy replay preference must pass. Check returns its problems, or none."""

    def check(self, item: LegacyReplayPreference) -> list[str]: ...


@dataclass
class LegacyReplayPreferenceSourceLengthRule:
    max_length: int

    def check(self, item: LegacyReplayPreference) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyReplayPreferenceRequiredCodeRule:
    message: str

    def check(self, item: LegacyReplayPreference) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyReplayPreferenceAllowedModelIdRule:
    allowed: list[str]

    def check(self, item: LegacyReplayPreference) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.model_id) in self.allowed:
            return [f"model id {item.model_id} is inconsistent"]
        return []


@dataclass
class LegacyReplayPreferenceVisibleGuardRule:
    limit: float

    def check(self, item: LegacyReplayPreference) -> list[str]:
        if item.visible and item.score > self.limit:
            return [f"score {item.score} exceeds {self.limit} while visible"]
        return []


@dataclass
class LegacyReplayPreferenceValidator:
    """Runs every rule of a legacy replay preference."""

    rules: list[LegacyReplayPreferenceRule]

    def validate(self, item: LegacyReplayPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyReplayPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyReplayPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_replay_preference_validator() -> LegacyReplayPreferenceValidator:
    return LegacyReplayPreferenceValidator(
        rules=[LegacyReplayPreferenceSourceLengthRule(max_length=32), LegacyReplayPreferenceRequiredCodeRule(message="legacy replay preference needs this field"), LegacyReplayPreferenceAllowedModelIdRule(allowed=["fallback"]), LegacyReplayPreferenceVisibleGuardRule(limit=4.1)],
    )


class LegacyReplayPreferenceStore(Protocol):
    """Keeps legacy replay preferences by code."""

    def find(self, code: str) -> LegacyReplayPreference | None: ...

    def save(self, item: LegacyReplayPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyReplayPreference]: ...


@dataclass
class MemoryLegacyReplayPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyReplayPreference]
    order: list[str]

    def find(self, code: str) -> LegacyReplayPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyReplayPreference) -> None:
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

    def list(self) -> list[LegacyReplayPreference]:
        out: list[LegacyReplayPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_replay_preference_store() -> LegacyReplayPreferenceStore:
    return MemoryLegacyReplayPreferenceStore(items={}, order=[])


@dataclass
class CachedLegacyReplayPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyReplayPreferenceStore
    entries: dict[str, LegacyReplayPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyReplayPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyReplayPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyReplayPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyReplayPreference]:
        return self.inner.list()


def new_cached_legacy_replay_preference_store(
    inner: MemoryLegacyReplayPreferenceStore,
    ttl: int,
    clock: Clock,
) -> LegacyReplayPreferenceStore:
    return CachedLegacyReplayPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyReplayPreferenceQuery:
    """Selects legacy replay preferences. Empty fields match all."""

    source: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyReplayPreference) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyReplayPreference]) -> list[LegacyReplayPreference]:
        matched: list[LegacyReplayPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_replay_preferences(
    store: LegacyReplayPreferenceStore,
    query: LegacyReplayPreferenceQuery,
) -> list[LegacyReplayPreference]:
    return query.apply(store.list())


class LegacyReplayPreferenceModifier(Protocol):
    """One step of the legacy replay preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyReplayPreference, value: float) -> float: ...


@dataclass
class CapLegacyReplayPreferenceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyReplayPreference, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedLegacyReplayPreferenceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyReplayPreference, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SourceLegacyReplayPreferenceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: LegacyReplayPreference, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingLegacyReplayPreferenceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyReplayPreference, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentLegacyReplayPreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyReplayPreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredLegacyReplayPreferenceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyReplayPreference, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LegacyReplayPreferenceEngine:
    """Runs the legacy replay preference steps in order and keeps a trace of each."""

    steps: list[LegacyReplayPreferenceModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LegacyReplayPreference) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[LegacyReplayPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_legacy_replay_preference_engine(flags: Registry) -> LegacyReplayPreferenceEngine:
    return LegacyReplayPreferenceEngine(
        steps=[CapLegacyReplayPreferenceAdjuster(cap=35978.0), FlaggedLegacyReplayPreferenceAdjuster(flags=flags, flag="legacy-replay-preference-regional", percent=-1.3), SourceLegacyReplayPreferenceAdjuster(factors={"west": 0.71, "central": 1.03, "online": 1.22}), RoundingLegacyReplayPreferenceAdjuster(step=1.0), PercentLegacyReplayPreferenceAdjuster(percent=-7.1), TieredLegacyReplayPreferenceAdjuster(bounds=[1570.0, 5496.0, 6710.0, 8857.0], rates=[1.07, 1.13, 0.85, 0.83])],
        trace=[],
        floor=2.0,
        ceiling=90291.6,
    )


@dataclass
class LegacyReplayPreferenceReport:
    """Totals of legacy replay preferences by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_legacy_replay_preference_report(
    title: str,
    items: list[LegacyReplayPreference],
    clock: Clock,
) -> LegacyReplayPreferenceReport:
    groups: dict[str, list[LegacyReplayPreference]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyReplayPreference] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return LegacyReplayPreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LegacyReplayPreferenceCoordinator:
    """Moves legacy replay preferences through their life cycle and keeps a journal of what it did."""

    store: LegacyReplayPreferenceStore
    validator: LegacyReplayPreferenceValidator
    clock: Clock
    journal: list[str]
    engine: LegacyReplayPreferenceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy replay preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyReplayPreferenceStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy replay preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyReplayPreferenceStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy replay preference {code} not found")
        result = self.engine.run(item)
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


def new_legacy_replay_preference_coordinator(
    store: LegacyReplayPreferenceStore,
    clock: Clock,
    flags: Registry,
) -> LegacyReplayPreferenceCoordinator:
    return LegacyReplayPreferenceCoordinator(
        store=store,
        validator=default_legacy_replay_preference_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_replay_preference_engine(flags),
    )


def merge_legacy_replay_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def legacy_replay_preference_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.1
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
