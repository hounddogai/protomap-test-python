"""Seasonal experiment digests: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalExperimentDigestStatus(StrEnum):
    """Where a seasonal experiment digest is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class SeasonalExperimentDigest:
    """A seasonal experiment digest. Its code is unique within a tenant."""

    code: str
    name: str
    column: str
    feature_name: str
    reviewer: str
    score: float
    status: SeasonalExperimentDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalExperimentDigestStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: SeasonalExperimentDigestStatus) -> bool:
        match self.status:
            case SeasonalExperimentDigestStatus.OPEN:
                match next_:
                    case SeasonalExperimentDigestStatus.IN_REVIEW | SeasonalExperimentDigestStatus.ARCHIVED:
                        return True
                return False
            case SeasonalExperimentDigestStatus.IN_REVIEW:
                match next_:
                    case SeasonalExperimentDigestStatus.ARCHIVED:
                        return True
                return False
            case SeasonalExperimentDigestStatus.RESOLVED:
                match next_:
                    case SeasonalExperimentDigestStatus.REOPENED | SeasonalExperimentDigestStatus.ARCHIVED:
                        return True
                return False
            case SeasonalExperimentDigestStatus.REOPENED:
                match next_:
                    case SeasonalExperimentDigestStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalExperimentDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal experiment digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> SeasonalExperimentDigest:
        return SeasonalExperimentDigest(
            code=self.code,
            name=self.name,
            column=self.column,
            feature_name=self.feature_name,
            reviewer=self.reviewer,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_seasonal_experiment_digest(code: str, name: str) -> SeasonalExperimentDigest:
    """Starts a seasonal experiment digest in status open."""
    return SeasonalExperimentDigest(
        code=code,
        name=name,
        column="",
        feature_name="",
        reviewer="",
        score=0.0,
        status=SeasonalExperimentDigestStatus.OPEN,
    )


class SeasonalExperimentDigestRule(Protocol):
    """A rule a seasonal experiment digest must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalExperimentDigest) -> list[str]: ...


@dataclass
class SeasonalExperimentDigestRequiredNameRule:
    message: str

    def check(self, item: SeasonalExperimentDigest) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalExperimentDigestAllowedCodeRule:
    allowed: list[str]

    def check(self, item: SeasonalExperimentDigest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is expired"]
        return []


@dataclass
class SeasonalExperimentDigestRequiredCodeRule:
    message: str

    def check(self, item: SeasonalExperimentDigest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalExperimentDigestCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalExperimentDigest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalExperimentDigestRequiredFeatureNameRule:
    message: str

    def check(self, item: SeasonalExperimentDigest) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalExperimentDigestValidator:
    """Runs every rule of a seasonal experiment digest."""

    rules: list[SeasonalExperimentDigestRule]

    def validate(self, item: SeasonalExperimentDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalExperimentDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalExperimentDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_experiment_digest_validator() -> SeasonalExperimentDigestValidator:
    return SeasonalExperimentDigestValidator(
        rules=[SeasonalExperimentDigestRequiredNameRule(message="seasonal experiment digest needs this field"), SeasonalExperimentDigestAllowedCodeRule(allowed=["rolling", "pending"]), SeasonalExperimentDigestRequiredCodeRule(message="seasonal experiment digest needs a value"), SeasonalExperimentDigestCodeLengthRule(max_length=80), SeasonalExperimentDigestRequiredFeatureNameRule(message="seasonal experiment digest needs a value")],
    )


class SeasonalExperimentDigestStore(Protocol):
    """Keeps seasonal experiment digests by code."""

    def find(self, code: str) -> SeasonalExperimentDigest | None: ...

    def save(self, item: SeasonalExperimentDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalExperimentDigest]: ...


@dataclass
class MemorySeasonalExperimentDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalExperimentDigest]
    order: list[str]

    def find(self, code: str) -> SeasonalExperimentDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalExperimentDigest) -> None:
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

    def list(self) -> list[SeasonalExperimentDigest]:
        out: list[SeasonalExperimentDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_experiment_digest_store() -> SeasonalExperimentDigestStore:
    return MemorySeasonalExperimentDigestStore(items={}, order=[])


@dataclass
class CachedSeasonalExperimentDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalExperimentDigestStore
    entries: dict[str, SeasonalExperimentDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalExperimentDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalExperimentDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalExperimentDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalExperimentDigest]:
        return self.inner.list()


def new_cached_seasonal_experiment_digest_store(
    inner: MemorySeasonalExperimentDigestStore,
    ttl: int,
    clock: Clock,
) -> SeasonalExperimentDigestStore:
    return CachedSeasonalExperimentDigestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalExperimentDigestQuery:
    """Selects seasonal experiment digests. Empty fields match all."""

    name: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalExperimentDigest) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalExperimentDigest]) -> list[SeasonalExperimentDigest]:
        matched: list[SeasonalExperimentDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_experiment_digests(
    store: SeasonalExperimentDigestStore,
    query: SeasonalExperimentDigestQuery,
) -> list[SeasonalExperimentDigest]:
    return query.apply(store.list())


class SeasonalExperimentDigestStep(Protocol):
    """One step of the seasonal experiment digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalExperimentDigest, value: float) -> float: ...


@dataclass
class RoundingSeasonalExperimentDigestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalExperimentDigest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class NameSeasonalExperimentDigestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: SeasonalExperimentDigest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class SeasonalExperimentDigestScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: SeasonalExperimentDigest, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class PercentSeasonalExperimentDigestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalExperimentDigest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedSeasonalExperimentDigestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalExperimentDigest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalExperimentDigestEngine:
    """Runs the seasonal experiment digest steps in order and keeps a trace of each."""

    steps: list[SeasonalExperimentDigestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SeasonalExperimentDigest) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalExperimentDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_seasonal_experiment_digest_engine(flags: Registry) -> SeasonalExperimentDigestEngine:
    return SeasonalExperimentDigestEngine(
        steps=[RoundingSeasonalExperimentDigestAdjuster(step=1.0), NameSeasonalExperimentDigestAdjuster(factors={"online": 0.96, "retail": 0.7}), SeasonalExperimentDigestScoreOffsetAdjuster(weight=0.79), PercentSeasonalExperimentDigestAdjuster(percent=-18.0), FlaggedSeasonalExperimentDigestAdjuster(flags=flags, flag="seasonal-experiment-digest-tiered", percent=9.5)],
        trace=[],
        floor=4.1,
        ceiling=65104.8,
    )


@dataclass
class SeasonalExperimentDigestReport:
    """Totals of seasonal experiment digests by name."""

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


def build_seasonal_experiment_digest_report(
    title: str,
    items: list[SeasonalExperimentDigest],
    clock: Clock,
) -> SeasonalExperimentDigestReport:
    groups: dict[str, list[SeasonalExperimentDigest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalExperimentDigest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return SeasonalExperimentDigestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SeasonalExperimentDigestDesk:
    """Moves seasonal experiment digests through their life cycle and keeps a journal of what it did."""

    store: SeasonalExperimentDigestStore
    validator: SeasonalExperimentDigestValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalExperimentDigestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal experiment digest {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalExperimentDigestStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal experiment digest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalExperimentDigestStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal experiment digest {code} not found")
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


def new_seasonal_experiment_digest_desk(
    store: SeasonalExperimentDigestStore,
    clock: Clock,
    flags: Registry,
) -> SeasonalExperimentDigestDesk:
    return SeasonalExperimentDigestDesk(
        store=store,
        validator=default_seasonal_experiment_digest_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_experiment_digest_engine(flags),
    )


def seasonal_experiment_digest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def seasonal_experiment_digest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.15
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_seasonal_experiment_digest_code(code: str) -> str:
    """Puts a seasonal experiment digest code in its canonical SED- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SED-"):
        return clean
    return f"SED-{clean.replace(' ', '-')}"


def merge_seasonal_experiment_digest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
