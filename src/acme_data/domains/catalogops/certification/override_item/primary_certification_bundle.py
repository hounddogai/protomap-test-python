"""Primary certification bundles: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryCertificationBundleStatus(StrEnum):
    """Where a primary certification bundle is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PrimaryCertificationBundle:
    """One primary certification bundle, with what the planners need to act on it."""

    code: str
    name: str
    threshold: float
    external_ref: str
    maximum: float
    floor_value: float
    accuracy: float
    status: PrimaryCertificationBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryCertificationBundleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PrimaryCertificationBundleStatus) -> bool:
        match self.status:
            case PrimaryCertificationBundleStatus.CREATED:
                return next_ == PrimaryCertificationBundleStatus.PUBLISHED or next_ == PrimaryCertificationBundleStatus.RETIRED
            case PrimaryCertificationBundleStatus.VALIDATED:
                return next_ == PrimaryCertificationBundleStatus.PUBLISHED or next_ == PrimaryCertificationBundleStatus.RETIRED
            case PrimaryCertificationBundleStatus.PUBLISHED:
                return next_ == PrimaryCertificationBundleStatus.RETIRED
        return False

    def move_to(self, next_: PrimaryCertificationBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary certification bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'primary certification bundle'} {self.code}"

    def effective_exposure(self) -> float:
        return round(self.maximum * self.accuracy, 2)

    def copy(self) -> PrimaryCertificationBundle:
        return PrimaryCertificationBundle(
            code=self.code,
            name=self.name,
            threshold=self.threshold,
            external_ref=self.external_ref,
            maximum=self.maximum,
            floor_value=self.floor_value,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_primary_certification_bundle(code: str, name: str) -> PrimaryCertificationBundle:
    """Starts a primary certification bundle in status created."""
    return PrimaryCertificationBundle(
        code=code,
        name=name,
        threshold=0.0,
        external_ref="",
        maximum=0.0,
        floor_value=0.0,
        accuracy=0.0,
        status=PrimaryCertificationBundleStatus.CREATED,
    )


class PrimaryCertificationBundleRule(Protocol):
    """A rule a primary certification bundle must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryCertificationBundle) -> list[str]: ...


@dataclass
class PrimaryCertificationBundleRequiredExternalRefRule:
    message: str

    def check(self, item: PrimaryCertificationBundle) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryCertificationBundleMaximumRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryCertificationBundle) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class PrimaryCertificationBundleRequiredCodeRule:
    message: str

    def check(self, item: PrimaryCertificationBundle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryCertificationBundleValidator:
    """Runs every rule of a primary certification bundle."""

    rules: list[PrimaryCertificationBundleRule]

    def validate(self, item: PrimaryCertificationBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryCertificationBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryCertificationBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_certification_bundle_validator() -> PrimaryCertificationBundleValidator:
    return PrimaryCertificationBundleValidator(
        rules=[PrimaryCertificationBundleRequiredExternalRefRule(message="primary certification bundle needs an entry"), PrimaryCertificationBundleMaximumRangeRule(min=2.8, max=2879.7), PrimaryCertificationBundleRequiredCodeRule(message="primary certification bundle needs this field")],
    )


class PrimaryCertificationBundleStore(Protocol):
    """Keeps primary certification bundles by code."""

    def find(self, code: str) -> PrimaryCertificationBundle | None: ...

    def save(self, item: PrimaryCertificationBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryCertificationBundle]: ...


@dataclass
class MemoryPrimaryCertificationBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryCertificationBundle]
    order: list[str]

    def find(self, code: str) -> PrimaryCertificationBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryCertificationBundle) -> None:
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

    def list(self) -> list[PrimaryCertificationBundle]:
        out: list[PrimaryCertificationBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_certification_bundle_store() -> PrimaryCertificationBundleStore:
    return MemoryPrimaryCertificationBundleStore(items={}, order=[])


@dataclass
class CachedPrimaryCertificationBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryCertificationBundleStore
    entries: dict[str, PrimaryCertificationBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryCertificationBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryCertificationBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryCertificationBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryCertificationBundle]:
        return self.inner.list()


def new_cached_primary_certification_bundle_store(
    inner: MemoryPrimaryCertificationBundleStore,
    ttl: int,
    clock: Clock,
) -> PrimaryCertificationBundleStore:
    return CachedPrimaryCertificationBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryCertificationBundleQuery:
    """Selects primary certification bundles. Empty fields match all."""

    name: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryCertificationBundle) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryCertificationBundle]) -> list[PrimaryCertificationBundle]:
        matched: list[PrimaryCertificationBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_certification_bundles(
    store: PrimaryCertificationBundleStore,
    query: PrimaryCertificationBundleQuery,
) -> list[PrimaryCertificationBundle]:
    return query.apply(store.list())


class PrimaryCertificationBundleStep(Protocol):
    """One step of the primary certification bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryCertificationBundle, value: float) -> float: ...


@dataclass
class PercentPrimaryCertificationBundleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryCertificationBundle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingPrimaryCertificationBundleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryCertificationBundle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class NamePrimaryCertificationBundleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: PrimaryCertificationBundle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredPrimaryCertificationBundleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryCertificationBundle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PrimaryCertificationBundleEngine:
    """Runs the primary certification bundle steps in order and keeps a trace of each."""

    steps: list[PrimaryCertificationBundleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PrimaryCertificationBundle) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryCertificationBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_primary_certification_bundle_engine() -> PrimaryCertificationBundleEngine:
    return PrimaryCertificationBundleEngine(
        steps=[PercentPrimaryCertificationBundleAdjuster(percent=-9.6), RoundingPrimaryCertificationBundleAdjuster(step=0.05), NamePrimaryCertificationBundleAdjuster(factors={"central": 1.1, "west": 0.7}), TieredPrimaryCertificationBundleAdjuster(bounds=[2732.0, 9877.0], rates=[1.01, 1.19])],
        trace=[],
        floor=5.0,
        ceiling=81275.4,
    )


@dataclass
class PrimaryCertificationBundleReport:
    """Totals of primary certification bundles by name."""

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


def build_primary_certification_bundle_report(
    title: str,
    items: list[PrimaryCertificationBundle],
    clock: Clock,
) -> PrimaryCertificationBundleReport:
    groups: dict[str, list[PrimaryCertificationBundle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryCertificationBundle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_exposure()), 2)
        counts[key] = len(members)
    return PrimaryCertificationBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_primary_certification_bundle(score: float) -> str:
    """Names the band a primary certification bundle score falls in."""
    if score < 6.3:
        return "low"
    if score < 82.0:
        return "ok"
    return "medium"


def probe_primary_certification_bundle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-certification-bundle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
