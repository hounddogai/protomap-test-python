"""Weighted glossary term scores: the record, its validation rules, stores, calculation, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedGlossaryTermScoreStatus(StrEnum):
    """Where a weighted glossary term score is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class WeightedGlossaryTermScore:
    """A weighted glossary term score. Its code is unique within a tenant."""

    code: str
    title: str
    threshold: float
    quantity: int
    sequence: int
    batch_size: int
    job_id: str
    row_count: int
    maximum: float
    priority: int
    freshness_hours: int
    status: WeightedGlossaryTermScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedGlossaryTermScoreStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: WeightedGlossaryTermScoreStatus) -> bool:
        match self.status:
            case WeightedGlossaryTermScoreStatus.PROPOSED:
                return next_ == WeightedGlossaryTermScoreStatus.REJECTED or next_ == WeightedGlossaryTermScoreStatus.WITHDRAWN
            case WeightedGlossaryTermScoreStatus.APPROVED:
                return next_ == WeightedGlossaryTermScoreStatus.REJECTED or next_ == WeightedGlossaryTermScoreStatus.WITHDRAWN
            case WeightedGlossaryTermScoreStatus.REJECTED:
                match next_:
                    case WeightedGlossaryTermScoreStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedGlossaryTermScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted glossary term score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_exposure(self) -> float:
        return round(self.maximum * float(self.quantity), 2)

    def copy(self) -> WeightedGlossaryTermScore:
        return WeightedGlossaryTermScore(
            code=self.code,
            title=self.title,
            threshold=self.threshold,
            quantity=self.quantity,
            sequence=self.sequence,
            batch_size=self.batch_size,
            job_id=self.job_id,
            row_count=self.row_count,
            maximum=self.maximum,
            priority=self.priority,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_weighted_glossary_term_score(code: str, title: str) -> WeightedGlossaryTermScore:
    """Starts a weighted glossary term score in status proposed."""
    return WeightedGlossaryTermScore(
        code=code,
        title=title,
        threshold=0.0,
        quantity=0,
        sequence=0,
        batch_size=0,
        job_id="",
        row_count=0,
        maximum=0.0,
        priority=0,
        freshness_hours=0,
        status=WeightedGlossaryTermScoreStatus.PROPOSED,
    )


class WeightedGlossaryTermScoreRule(Protocol):
    """A rule a weighted glossary term score must pass. Check returns its problems, or none."""

    def check(self, item: WeightedGlossaryTermScore) -> list[str]: ...


@dataclass
class WeightedGlossaryTermScoreRequiredJobIdRule:
    message: str

    def check(self, item: WeightedGlossaryTermScore) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedGlossaryTermScoreBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: WeightedGlossaryTermScore) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class WeightedGlossaryTermScoreQuantityRangeRule:
    min: int
    max: int

    def check(self, item: WeightedGlossaryTermScore) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedGlossaryTermScoreCodePrefixRule:
    prefix: str

    def check(self, item: WeightedGlossaryTermScore) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedGlossaryTermScoreAllowedTitleRule:
    allowed: list[str]

    def check(self, item: WeightedGlossaryTermScore) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is out of range"]
        return []


@dataclass
class WeightedGlossaryTermScoreValidator:
    """Runs every rule of a weighted glossary term score."""

    rules: list[WeightedGlossaryTermScoreRule]

    def validate(self, item: WeightedGlossaryTermScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedGlossaryTermScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedGlossaryTermScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_glossary_term_score_validator() -> WeightedGlossaryTermScoreValidator:
    return WeightedGlossaryTermScoreValidator(
        rules=[WeightedGlossaryTermScoreRequiredJobIdRule(message="weighted glossary term score needs a value"), WeightedGlossaryTermScoreBatchSizeRangeRule(min=32, max=86400), WeightedGlossaryTermScoreQuantityRangeRule(min=16, max=120), WeightedGlossaryTermScoreCodePrefixRule(prefix="ACM"), WeightedGlossaryTermScoreAllowedTitleRule(allowed=["default", "adaptive", "pending"])],
    )


class WeightedGlossaryTermScoreStore(Protocol):
    """Keeps weighted glossary term scores by code."""

    def find(self, code: str) -> WeightedGlossaryTermScore | None: ...

    def save(self, item: WeightedGlossaryTermScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedGlossaryTermScore]: ...


@dataclass
class MemoryWeightedGlossaryTermScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedGlossaryTermScore]
    order: list[str]

    def find(self, code: str) -> WeightedGlossaryTermScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedGlossaryTermScore) -> None:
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

    def list(self) -> list[WeightedGlossaryTermScore]:
        out: list[WeightedGlossaryTermScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_glossary_term_score_store() -> WeightedGlossaryTermScoreStore:
    return MemoryWeightedGlossaryTermScoreStore(items={}, order=[])


@dataclass
class CachedWeightedGlossaryTermScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedGlossaryTermScoreStore
    entries: dict[str, WeightedGlossaryTermScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedGlossaryTermScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedGlossaryTermScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedGlossaryTermScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedGlossaryTermScore]:
        return self.inner.list()


def new_cached_weighted_glossary_term_score_store(
    inner: MemoryWeightedGlossaryTermScoreStore,
    ttl: int,
    clock: Clock,
) -> WeightedGlossaryTermScoreStore:
    return CachedWeightedGlossaryTermScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedGlossaryTermScoreQuery:
    """Selects weighted glossary term scores. Empty fields match all."""

    title: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedGlossaryTermScore) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedGlossaryTermScore]) -> list[WeightedGlossaryTermScore]:
        matched: list[WeightedGlossaryTermScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_glossary_term_scores(
    store: WeightedGlossaryTermScoreStore,
    query: WeightedGlossaryTermScoreQuery,
) -> list[WeightedGlossaryTermScore]:
    return query.apply(store.list())


class WeightedGlossaryTermScoreModifier(Protocol):
    """One step of the weighted glossary term score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedGlossaryTermScore, value: float) -> float: ...


@dataclass
class WeightedGlossaryTermScoreThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: WeightedGlossaryTermScore, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class TieredWeightedGlossaryTermScoreAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedGlossaryTermScore, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumWeightedGlossaryTermScoreAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedGlossaryTermScore, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class WeightedGlossaryTermScoreEngine:
    """Runs the weighted glossary term score steps in order and keeps a trace of each."""

    steps: list[WeightedGlossaryTermScoreModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: WeightedGlossaryTermScore) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[WeightedGlossaryTermScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_weighted_glossary_term_score_engine() -> WeightedGlossaryTermScoreEngine:
    return WeightedGlossaryTermScoreEngine(
        steps=[WeightedGlossaryTermScoreThresholdOffsetAdjuster(weight=0.4), TieredWeightedGlossaryTermScoreAdjuster(bounds=[1147.0, 8262.0], rates=[0.88, 0.93]), MinimumWeightedGlossaryTermScoreAdjuster(minimum=35.7)],
        trace=[],
        floor=2.5,
        ceiling=46120.6,
    )


@dataclass
class WeightedGlossaryTermScoreReport:
    """Totals of weighted glossary term scores by title."""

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


def build_weighted_glossary_term_score_report(
    title: str,
    items: list[WeightedGlossaryTermScore],
    clock: Clock,
) -> WeightedGlossaryTermScoreReport:
    groups: dict[str, list[WeightedGlossaryTermScore]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedGlossaryTermScore] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_exposure()), 2)
        counts[key] = len(members)
    return WeightedGlossaryTermScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class WeightedGlossaryTermScoreWorkflow:
    """Moves weighted glossary term scores through their life cycle and keeps a journal of what it did."""

    store: WeightedGlossaryTermScoreStore
    validator: WeightedGlossaryTermScoreValidator
    clock: Clock
    journal: list[str]
    engine: WeightedGlossaryTermScoreEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted glossary term score {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedGlossaryTermScoreStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted glossary term score {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedGlossaryTermScoreStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted glossary term score {code} not found")
        result = self.engine.run(item)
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


def new_weighted_glossary_term_score_workflow(
    store: WeightedGlossaryTermScoreStore,
    clock: Clock,
) -> WeightedGlossaryTermScoreWorkflow:
    return WeightedGlossaryTermScoreWorkflow(
        store=store,
        validator=default_weighted_glossary_term_score_validator(),
        clock=clock,
        journal=[],
        engine=default_weighted_glossary_term_score_engine(),
    )


def normalize_weighted_glossary_term_score_code(code: str) -> str:
    """Puts a weighted glossary term score code in its canonical WGTS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WGTS-"):
        return clean
    return f"WGTS-{clean.replace(' ', '-')}"


def weighted_glossary_term_score_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60
