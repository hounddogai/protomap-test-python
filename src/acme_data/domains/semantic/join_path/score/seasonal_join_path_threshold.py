"""Seasonal join path thresholds: the record, its validation rules, stores, calculation, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalJoinPathThresholdStatus(StrEnum):
    """Where a seasonal join path threshold is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class SeasonalJoinPathThreshold:
    """One seasonal join path threshold, with what the planners need to act on it."""

    code: str
    name: str
    version: int
    description: str
    feature_name: str
    column: str
    status: SeasonalJoinPathThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalJoinPathThresholdStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: SeasonalJoinPathThresholdStatus) -> bool:
        match self.status:
            case SeasonalJoinPathThresholdStatus.PROPOSED:
                match next_:
                    case SeasonalJoinPathThresholdStatus.REJECTED | SeasonalJoinPathThresholdStatus.WITHDRAWN:
                        return True
                return False
            case SeasonalJoinPathThresholdStatus.APPROVED:
                match next_:
                    case SeasonalJoinPathThresholdStatus.REJECTED | SeasonalJoinPathThresholdStatus.WITHDRAWN:
                        return True
                return False
            case SeasonalJoinPathThresholdStatus.REJECTED:
                return next_ == SeasonalJoinPathThresholdStatus.WITHDRAWN
        return False

    def move_to(self, next_: SeasonalJoinPathThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal join path threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def measured_value(self) -> float:
        return float(self.version)

    def copy(self) -> SeasonalJoinPathThreshold:
        return SeasonalJoinPathThreshold(
            code=self.code,
            name=self.name,
            version=self.version,
            description=self.description,
            feature_name=self.feature_name,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_seasonal_join_path_threshold(code: str, name: str) -> SeasonalJoinPathThreshold:
    """Starts a seasonal join path threshold in status proposed."""
    return SeasonalJoinPathThreshold(
        code=code,
        name=name,
        version=0,
        description="",
        feature_name="",
        column="",
        status=SeasonalJoinPathThresholdStatus.PROPOSED,
    )


class SeasonalJoinPathThresholdRule(Protocol):
    """A rule a seasonal join path threshold must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalJoinPathThreshold) -> list[str]: ...


@dataclass
class SeasonalJoinPathThresholdRequiredDescriptionRule:
    message: str

    def check(self, item: SeasonalJoinPathThreshold) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalJoinPathThresholdCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalJoinPathThreshold) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalJoinPathThresholdDescriptionLengthRule:
    max_length: int

    def check(self, item: SeasonalJoinPathThreshold) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalJoinPathThresholdRequiredCodeRule:
    message: str

    def check(self, item: SeasonalJoinPathThreshold) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalJoinPathThresholdValidator:
    """Runs every rule of a seasonal join path threshold."""

    rules: list[SeasonalJoinPathThresholdRule]

    def validate(self, item: SeasonalJoinPathThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalJoinPathThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalJoinPathThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_join_path_threshold_validator() -> SeasonalJoinPathThresholdValidator:
    return SeasonalJoinPathThresholdValidator(
        rules=[SeasonalJoinPathThresholdRequiredDescriptionRule(message="seasonal join path threshold needs an entry"), SeasonalJoinPathThresholdCodeLengthRule(max_length=3600), SeasonalJoinPathThresholdDescriptionLengthRule(max_length=1000), SeasonalJoinPathThresholdRequiredCodeRule(message="seasonal join path threshold needs an entry")],
    )


class SeasonalJoinPathThresholdStore(Protocol):
    """Keeps seasonal join path thresholds by code."""

    def find(self, code: str) -> SeasonalJoinPathThreshold | None: ...

    def save(self, item: SeasonalJoinPathThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalJoinPathThreshold]: ...


@dataclass
class MemorySeasonalJoinPathThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalJoinPathThreshold]
    order: list[str]

    def find(self, code: str) -> SeasonalJoinPathThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalJoinPathThreshold) -> None:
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

    def list(self) -> list[SeasonalJoinPathThreshold]:
        out: list[SeasonalJoinPathThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_join_path_threshold_store() -> SeasonalJoinPathThresholdStore:
    return MemorySeasonalJoinPathThresholdStore(items={}, order=[])


@dataclass
class CachedSeasonalJoinPathThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalJoinPathThresholdStore
    entries: dict[str, SeasonalJoinPathThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalJoinPathThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalJoinPathThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalJoinPathThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalJoinPathThreshold]:
        return self.inner.list()


def new_cached_seasonal_join_path_threshold_store(
    inner: MemorySeasonalJoinPathThresholdStore,
    ttl: int,
    clock: Clock,
) -> SeasonalJoinPathThresholdStore:
    return CachedSeasonalJoinPathThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalJoinPathThresholdQuery:
    """Selects seasonal join path thresholds. Empty fields match all."""

    name: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalJoinPathThreshold) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalJoinPathThreshold]) -> list[SeasonalJoinPathThreshold]:
        matched: list[SeasonalJoinPathThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_join_path_thresholds(
    store: SeasonalJoinPathThresholdStore,
    query: SeasonalJoinPathThresholdQuery,
) -> list[SeasonalJoinPathThreshold]:
    return query.apply(store.list())


class SeasonalJoinPathThresholdAdjuster(Protocol):
    """One step of the seasonal join path threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalJoinPathThreshold, value: float) -> float: ...


@dataclass
class NameSeasonalJoinPathThresholdAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: SeasonalJoinPathThreshold, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapSeasonalJoinPathThresholdAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalJoinPathThreshold, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SeasonalJoinPathThresholdVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: SeasonalJoinPathThreshold, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class FlaggedSeasonalJoinPathThresholdAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalJoinPathThreshold, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalJoinPathThresholdEngine:
    """Runs the seasonal join path threshold steps in order and keeps a trace of each."""

    steps: list[SeasonalJoinPathThresholdAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SeasonalJoinPathThreshold) -> float:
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

    def evaluate_all(self, items: list[SeasonalJoinPathThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_seasonal_join_path_threshold_engine(flags: Registry) -> SeasonalJoinPathThresholdEngine:
    return SeasonalJoinPathThresholdEngine(
        steps=[NameSeasonalJoinPathThresholdAdjuster(factors={"north": 1.03, "central": 1.05, "west": 1.36}), CapSeasonalJoinPathThresholdAdjuster(cap=25351.0), SeasonalJoinPathThresholdVersionOffsetAdjuster(weight=0.3), FlaggedSeasonalJoinPathThresholdAdjuster(flags=flags, flag="seasonal-join-path-threshold-batched", percent=-1.6)],
        trace=[],
        floor=2.7,
        ceiling=16388.1,
    )


@dataclass
class SeasonalJoinPathThresholdReport:
    """Totals of seasonal join path thresholds by name."""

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


def build_seasonal_join_path_threshold_report(
    title: str,
    items: list[SeasonalJoinPathThreshold],
    clock: Clock,
) -> SeasonalJoinPathThresholdReport:
    groups: dict[str, list[SeasonalJoinPathThreshold]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalJoinPathThreshold] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return SeasonalJoinPathThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SeasonalJoinPathThresholdCoordinator:
    """Moves seasonal join path thresholds through their life cycle and keeps a journal of what it did."""

    store: SeasonalJoinPathThresholdStore
    validator: SeasonalJoinPathThresholdValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalJoinPathThresholdEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal join path threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalJoinPathThresholdStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal join path threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalJoinPathThresholdStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal join path threshold {code} not found")
        result = self.engine.run(item)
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


def new_seasonal_join_path_threshold_coordinator(
    store: SeasonalJoinPathThresholdStore,
    clock: Clock,
    flags: Registry,
) -> SeasonalJoinPathThresholdCoordinator:
    return SeasonalJoinPathThresholdCoordinator(
        store=store,
        validator=default_seasonal_join_path_threshold_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_join_path_threshold_engine(flags),
    )


def seasonal_join_path_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.56
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_seasonal_join_path_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def seasonal_join_path_threshold_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def normalize_seasonal_join_path_threshold_code(code: str) -> str:
    """Puts a seasonal join path threshold code in its canonical SJPT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SJPT-"):
        return clean
    return f"SJPT-{clean.replace(' ', '-')}"
