"""Lenient glossary term summaries: the record, its validation rules, stores, calculation, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize


class LenientGlossaryTermSummaryStatus(StrEnum):
    """Where a lenient glossary term summary is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LenientGlossaryTermSummary:
    """A lenient glossary term summary. Its code is unique within a tenant."""

    code: str
    name: str
    sequence: int
    title: str
    threshold: float
    archived: bool
    capacity: int
    source: str
    rate: float
    description: str
    status: LenientGlossaryTermSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientGlossaryTermSummaryStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LenientGlossaryTermSummaryStatus) -> bool:
        match self.status:
            case LenientGlossaryTermSummaryStatus.IDLE:
                return next_ == LenientGlossaryTermSummaryStatus.STOPPED
            case LenientGlossaryTermSummaryStatus.WARMING:
                return next_ == LenientGlossaryTermSummaryStatus.READY or next_ == LenientGlossaryTermSummaryStatus.DRAINING
            case LenientGlossaryTermSummaryStatus.READY:
                return next_ == LenientGlossaryTermSummaryStatus.DRAINING or next_ == LenientGlossaryTermSummaryStatus.STOPPED
            case LenientGlossaryTermSummaryStatus.DRAINING:
                match next_:
                    case LenientGlossaryTermSummaryStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientGlossaryTermSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient glossary term summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'lenient glossary term summary'} {self.code}"

    def weighted_volume(self) -> float:
        return round(float(self.capacity) - self.threshold, 2)

    def copy(self) -> LenientGlossaryTermSummary:
        return LenientGlossaryTermSummary(
            code=self.code,
            name=self.name,
            sequence=self.sequence,
            title=self.title,
            threshold=self.threshold,
            archived=self.archived,
            capacity=self.capacity,
            source=self.source,
            rate=self.rate,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_lenient_glossary_term_summary(code: str, name: str) -> LenientGlossaryTermSummary:
    """Starts a lenient glossary term summary in status idle."""
    return LenientGlossaryTermSummary(
        code=code,
        name=name,
        sequence=0,
        title="",
        threshold=0.0,
        archived=False,
        capacity=0,
        source="",
        rate=0.0,
        description="",
        status=LenientGlossaryTermSummaryStatus.IDLE,
    )


class LenientGlossaryTermSummaryRule(Protocol):
    """A rule a lenient glossary term summary must pass. Check returns its problems, or none."""

    def check(self, item: LenientGlossaryTermSummary) -> list[str]: ...


@dataclass
class LenientGlossaryTermSummaryNameLengthRule:
    max_length: int

    def check(self, item: LenientGlossaryTermSummary) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientGlossaryTermSummaryRequiredTitleRule:
    message: str

    def check(self, item: LenientGlossaryTermSummary) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientGlossaryTermSummaryTitleLengthRule:
    max_length: int

    def check(self, item: LenientGlossaryTermSummary) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientGlossaryTermSummaryValidator:
    """Runs every rule of a lenient glossary term summary."""

    rules: list[LenientGlossaryTermSummaryRule]

    def validate(self, item: LenientGlossaryTermSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientGlossaryTermSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientGlossaryTermSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_glossary_term_summary_validator() -> LenientGlossaryTermSummaryValidator:
    return LenientGlossaryTermSummaryValidator(
        rules=[LenientGlossaryTermSummaryNameLengthRule(max_length=32), LenientGlossaryTermSummaryRequiredTitleRule(message="lenient glossary term summary needs a value"), LenientGlossaryTermSummaryTitleLengthRule(max_length=120)],
    )


class LenientGlossaryTermSummaryStore(Protocol):
    """Keeps lenient glossary term summaries by code."""

    def find(self, code: str) -> LenientGlossaryTermSummary | None: ...

    def save(self, item: LenientGlossaryTermSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientGlossaryTermSummary]: ...


@dataclass
class MemoryLenientGlossaryTermSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientGlossaryTermSummary]
    order: list[str]

    def find(self, code: str) -> LenientGlossaryTermSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientGlossaryTermSummary) -> None:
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

    def list(self) -> list[LenientGlossaryTermSummary]:
        out: list[LenientGlossaryTermSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_glossary_term_summary_store() -> LenientGlossaryTermSummaryStore:
    return MemoryLenientGlossaryTermSummaryStore(items={}, order=[])


@dataclass
class CachedLenientGlossaryTermSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientGlossaryTermSummaryStore
    entries: dict[str, LenientGlossaryTermSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientGlossaryTermSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientGlossaryTermSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientGlossaryTermSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientGlossaryTermSummary]:
        return self.inner.list()


def new_cached_lenient_glossary_term_summary_store(
    inner: MemoryLenientGlossaryTermSummaryStore,
    ttl: int,
    clock: Clock,
) -> LenientGlossaryTermSummaryStore:
    return CachedLenientGlossaryTermSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientGlossaryTermSummaryQuery:
    """Selects lenient glossary term summaries. Empty fields match all."""

    source: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientGlossaryTermSummary) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientGlossaryTermSummary]) -> list[LenientGlossaryTermSummary]:
        matched: list[LenientGlossaryTermSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_glossary_term_summaries(
    store: LenientGlossaryTermSummaryStore,
    query: LenientGlossaryTermSummaryQuery,
) -> list[LenientGlossaryTermSummary]:
    return query.apply(store.list())


class LenientGlossaryTermSummaryStep(Protocol):
    """One step of the lenient glossary term summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientGlossaryTermSummary, value: float) -> float: ...


@dataclass
class TieredLenientGlossaryTermSummaryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientGlossaryTermSummary, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SourceLenientGlossaryTermSummaryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: LenientGlossaryTermSummary, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class LenientGlossaryTermSummaryRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: LenientGlossaryTermSummary, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class MinimumLenientGlossaryTermSummaryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientGlossaryTermSummary, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedLenientGlossaryTermSummaryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientGlossaryTermSummary, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientGlossaryTermSummaryEngine:
    """Runs the lenient glossary term summary steps in order and keeps a trace of each."""

    steps: list[LenientGlossaryTermSummaryStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LenientGlossaryTermSummary) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientGlossaryTermSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_lenient_glossary_term_summary_engine(flags: Registry) -> LenientGlossaryTermSummaryEngine:
    return LenientGlossaryTermSummaryEngine(
        steps=[TieredLenientGlossaryTermSummaryAdjuster(bounds=[1840.0, 4351.0, 6655.0, 8609.0], rates=[1.15, 1.1, 0.97, 0.8]), SourceLenientGlossaryTermSummaryAdjuster(factors={"east": 1.16}), LenientGlossaryTermSummaryRateOffsetAdjuster(weight=1.34), MinimumLenientGlossaryTermSummaryAdjuster(minimum=21.7), FlaggedLenientGlossaryTermSummaryAdjuster(flags=flags, flag="lenient-glossary-term-summary-manual", percent=-2.4)],
        trace=[],
        floor=4.3,
        ceiling=51749.8,
    )


@dataclass
class LenientGlossaryTermSummaryDesk:
    """Moves lenient glossary term summaries through their life cycle and keeps a journal of what it did."""

    store: LenientGlossaryTermSummaryStore
    validator: LenientGlossaryTermSummaryValidator
    clock: Clock
    journal: list[str]
    engine: LenientGlossaryTermSummaryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient glossary term summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientGlossaryTermSummaryStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient glossary term summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientGlossaryTermSummaryStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient glossary term summary {code} not found")
        result = self.engine.evaluate(item)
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


def new_lenient_glossary_term_summary_desk(
    store: LenientGlossaryTermSummaryStore,
    clock: Clock,
    flags: Registry,
) -> LenientGlossaryTermSummaryDesk:
    return LenientGlossaryTermSummaryDesk(
        store=store,
        validator=default_lenient_glossary_term_summary_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_glossary_term_summary_engine(flags),
    )


def lenient_glossary_term_summary_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def lenient_glossary_term_summary_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.26
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_lenient_glossary_term_summary_code(code: str) -> str:
    """Puts a lenient glossary term summary code in its canonical LGTS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LGTS-"):
        return clean
    return f"LGTS-{clean.replace(' ', '-')}"
