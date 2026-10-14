"""Glossary term bundles: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class GlossaryTermBundleStatus(StrEnum):
    """Where a glossary term bundle is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class GlossaryTermBundle:
    """The record of a glossary term bundle and its current status."""

    code: str
    label: str
    attributes: dict[str, str]
    unit: str
    sample_rate: float
    segment: str
    timezone: str
    status: GlossaryTermBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlossaryTermBundleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: GlossaryTermBundleStatus) -> bool:
        match self.status:
            case GlossaryTermBundleStatus.CREATED:
                match next_:
                    case GlossaryTermBundleStatus.PUBLISHED | GlossaryTermBundleStatus.RETIRED:
                        return True
                return False
            case GlossaryTermBundleStatus.VALIDATED:
                return next_ == GlossaryTermBundleStatus.RETIRED
            case GlossaryTermBundleStatus.PUBLISHED:
                match next_:
                    case GlossaryTermBundleStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: GlossaryTermBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"glossary term bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'glossary term bundle'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return self.sample_rate

    def copy(self) -> GlossaryTermBundle:
        return GlossaryTermBundle(
            code=self.code,
            label=self.label,
            attributes=self.attributes,
            unit=self.unit,
            sample_rate=self.sample_rate,
            segment=self.segment,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_glossary_term_bundle(code: str, label: str) -> GlossaryTermBundle:
    """Starts a glossary term bundle in status created."""
    return GlossaryTermBundle(
        code=code,
        label=label,
        attributes={},
        unit="",
        sample_rate=0.0,
        segment="",
        timezone="",
        status=GlossaryTermBundleStatus.CREATED,
    )


class GlossaryTermBundleRule(Protocol):
    """A rule a glossary term bundle must pass. Check returns its problems, or none."""

    def check(self, item: GlossaryTermBundle) -> list[str]: ...


@dataclass
class GlossaryTermBundleRequiredUnitRule:
    message: str

    def check(self, item: GlossaryTermBundle) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class GlossaryTermBundleRequiredCodeRule:
    message: str

    def check(self, item: GlossaryTermBundle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlossaryTermBundleSegmentLengthRule:
    max_length: int

    def check(self, item: GlossaryTermBundle) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlossaryTermBundleValidator:
    """Runs every rule of a glossary term bundle."""

    rules: list[GlossaryTermBundleRule]

    def validate(self, item: GlossaryTermBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlossaryTermBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlossaryTermBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_glossary_term_bundle_validator() -> GlossaryTermBundleValidator:
    return GlossaryTermBundleValidator(
        rules=[GlossaryTermBundleRequiredUnitRule(message="glossary term bundle needs an entry"), GlossaryTermBundleRequiredCodeRule(message="glossary term bundle needs a value"), GlossaryTermBundleSegmentLengthRule(max_length=86400)],
    )


class GlossaryTermBundleStore(Protocol):
    """Keeps glossary term bundles by code."""

    def find(self, code: str) -> GlossaryTermBundle | None: ...

    def save(self, item: GlossaryTermBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlossaryTermBundle]: ...


@dataclass
class MemoryGlossaryTermBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlossaryTermBundle]
    order: list[str]

    def find(self, code: str) -> GlossaryTermBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlossaryTermBundle) -> None:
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

    def list(self) -> list[GlossaryTermBundle]:
        out: list[GlossaryTermBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_glossary_term_bundle_store() -> GlossaryTermBundleStore:
    return MemoryGlossaryTermBundleStore(items={}, order=[])


@dataclass
class CachedGlossaryTermBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlossaryTermBundleStore
    entries: dict[str, GlossaryTermBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlossaryTermBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlossaryTermBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlossaryTermBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlossaryTermBundle]:
        return self.inner.list()


def new_cached_glossary_term_bundle_store(
    inner: MemoryGlossaryTermBundleStore,
    ttl: int,
    clock: Clock,
) -> GlossaryTermBundleStore:
    return CachedGlossaryTermBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlossaryTermBundleQuery:
    """Selects glossary term bundles. Empty fields match all."""

    unit: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlossaryTermBundle) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlossaryTermBundle]) -> list[GlossaryTermBundle]:
        matched: list[GlossaryTermBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_glossary_term_bundles(
    store: GlossaryTermBundleStore,
    query: GlossaryTermBundleQuery,
) -> list[GlossaryTermBundle]:
    return query.apply(store.list())


class GlossaryTermBundleAdjuster(Protocol):
    """One step of the glossary term bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlossaryTermBundle, value: float) -> float: ...


@dataclass
class GlossaryTermBundleSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: GlossaryTermBundle, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class MinimumGlossaryTermBundleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlossaryTermBundle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingGlossaryTermBundleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlossaryTermBundle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredGlossaryTermBundleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlossaryTermBundle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class GlossaryTermBundleEngine:
    """Runs the glossary term bundle steps in order and keeps a trace of each."""

    steps: list[GlossaryTermBundleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: GlossaryTermBundle) -> float:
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

    def evaluate_all(self, items: list[GlossaryTermBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_glossary_term_bundle_engine() -> GlossaryTermBundleEngine:
    return GlossaryTermBundleEngine(
        steps=[GlossaryTermBundleSampleRateOffsetAdjuster(weight=1.9), MinimumGlossaryTermBundleAdjuster(minimum=13.6), RoundingGlossaryTermBundleAdjuster(step=5.0), TieredGlossaryTermBundleAdjuster(bounds=[6096.0, 8599.0], rates=[1.02, 1.12])],
        trace=[],
        floor=1.2,
        ceiling=18891.0,
    )


def classify_glossary_term_bundle(score: float) -> str:
    """Names the band a glossary term bundle score falls in."""
    if score < 23.3:
        return "watch"
    if score < 54.4:
        return "elevated"
    if score < 84.1:
        return "low"
    return "medium"


def normalize_glossary_term_bundle_code(code: str) -> str:
    """Puts a glossary term bundle code in its canonical GTB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GTB-"):
        return clean
    return f"GTB-{clean.replace(' ', '-')}"
