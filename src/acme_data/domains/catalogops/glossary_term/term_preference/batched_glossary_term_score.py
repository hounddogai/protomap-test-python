"""Batched glossary term scores: the record, its validation rules, stores, calculation, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.domain.proposal.batched_domain_bundle import BatchedDomainBundle
from acme_data.domains.catalogops.domain.proposal.regional_domain_proposal import regional_domain_proposal_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedGlossaryTermScoreStatus(StrEnum):
    """Where a batched glossary term score is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class BatchedGlossaryTermScore:
    """A batched glossary term score as the glossary term team keeps it."""

    code: str
    name: str
    currency: str
    unit: str
    checksum: str
    score: float
    status: BatchedGlossaryTermScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedGlossaryTermScoreStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: BatchedGlossaryTermScoreStatus) -> bool:
        match self.status:
            case BatchedGlossaryTermScoreStatus.IDLE:
                return next_ == BatchedGlossaryTermScoreStatus.WARMING
            case BatchedGlossaryTermScoreStatus.WARMING:
                return next_ == BatchedGlossaryTermScoreStatus.DRAINING
            case BatchedGlossaryTermScoreStatus.READY:
                match next_:
                    case BatchedGlossaryTermScoreStatus.DRAINING | BatchedGlossaryTermScoreStatus.STOPPED:
                        return True
                return False
            case BatchedGlossaryTermScoreStatus.DRAINING:
                match next_:
                    case BatchedGlossaryTermScoreStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedGlossaryTermScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched glossary term score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'batched glossary term score'} {self.code}"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> BatchedGlossaryTermScore:
        return BatchedGlossaryTermScore(
            code=self.code,
            name=self.name,
            currency=self.currency,
            unit=self.unit,
            checksum=self.checksum,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_batched_glossary_term_score(code: str, name: str) -> BatchedGlossaryTermScore:
    """Starts a batched glossary term score in status idle."""
    return BatchedGlossaryTermScore(
        code=code,
        name=name,
        currency="",
        unit="",
        checksum="",
        score=0.0,
        status=BatchedGlossaryTermScoreStatus.IDLE,
    )


class BatchedGlossaryTermScoreRule(Protocol):
    """A rule a batched glossary term score must pass. Check returns its problems, or none."""

    def check(self, item: BatchedGlossaryTermScore) -> list[str]: ...


@dataclass
class BatchedGlossaryTermScoreCodePrefixRule:
    prefix: str

    def check(self, item: BatchedGlossaryTermScore) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedGlossaryTermScoreCodeLengthRule:
    max_length: int

    def check(self, item: BatchedGlossaryTermScore) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedGlossaryTermScoreScoreRangeRule:
    min: float
    max: float

    def check(self, item: BatchedGlossaryTermScore) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedGlossaryTermScoreValidator:
    """Runs every rule of a batched glossary term score."""

    rules: list[BatchedGlossaryTermScoreRule]

    def validate(self, item: BatchedGlossaryTermScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedGlossaryTermScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedGlossaryTermScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_glossary_term_score_validator() -> BatchedGlossaryTermScoreValidator:
    return BatchedGlossaryTermScoreValidator(
        rules=[BatchedGlossaryTermScoreCodePrefixRule(prefix="X"), BatchedGlossaryTermScoreCodeLengthRule(max_length=255), BatchedGlossaryTermScoreScoreRangeRule(min=9.3, max=1721.5)],
    )


class BatchedGlossaryTermScoreStore(Protocol):
    """Keeps batched glossary term scores by code."""

    def find(self, code: str) -> BatchedGlossaryTermScore | None: ...

    def save(self, item: BatchedGlossaryTermScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedGlossaryTermScore]: ...


@dataclass
class MemoryBatchedGlossaryTermScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedGlossaryTermScore]
    order: list[str]

    def find(self, code: str) -> BatchedGlossaryTermScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedGlossaryTermScore) -> None:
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

    def list(self) -> list[BatchedGlossaryTermScore]:
        out: list[BatchedGlossaryTermScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_glossary_term_score_store() -> BatchedGlossaryTermScoreStore:
    return MemoryBatchedGlossaryTermScoreStore(items={}, order=[])


@dataclass
class CachedBatchedGlossaryTermScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedGlossaryTermScoreStore
    entries: dict[str, BatchedGlossaryTermScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedGlossaryTermScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedGlossaryTermScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedGlossaryTermScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedGlossaryTermScore]:
        return self.inner.list()


def new_cached_batched_glossary_term_score_store(
    inner: MemoryBatchedGlossaryTermScoreStore,
    ttl: int,
    clock: Clock,
) -> BatchedGlossaryTermScoreStore:
    return CachedBatchedGlossaryTermScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedGlossaryTermScoreQuery:
    """Selects batched glossary term scores. Empty fields match all."""

    unit: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedGlossaryTermScore) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedGlossaryTermScore]) -> list[BatchedGlossaryTermScore]:
        matched: list[BatchedGlossaryTermScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_glossary_term_scores(
    store: BatchedGlossaryTermScoreStore,
    query: BatchedGlossaryTermScoreQuery,
) -> list[BatchedGlossaryTermScore]:
    return query.apply(store.list())


class BatchedGlossaryTermScoreAdjuster(Protocol):
    """One step of the batched glossary term score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedGlossaryTermScore, value: float) -> float: ...


@dataclass
class MinimumBatchedGlossaryTermScoreAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedGlossaryTermScore, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingBatchedGlossaryTermScoreAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedGlossaryTermScore, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredBatchedGlossaryTermScoreAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedGlossaryTermScore, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedBatchedGlossaryTermScoreAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedGlossaryTermScore, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapBatchedGlossaryTermScoreAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedGlossaryTermScore, value: float) -> float:
        return min(value, self.cap)


@dataclass
class BatchedGlossaryTermScoreEngine:
    """Runs the batched glossary term score steps in order and keeps a trace of each."""

    steps: list[BatchedGlossaryTermScoreAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: BatchedGlossaryTermScore) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedGlossaryTermScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_batched_glossary_term_score_engine(flags: Registry) -> BatchedGlossaryTermScoreEngine:
    return BatchedGlossaryTermScoreEngine(
        steps=[MinimumBatchedGlossaryTermScoreAdjuster(minimum=29.1), RoundingBatchedGlossaryTermScoreAdjuster(step=0.05), TieredBatchedGlossaryTermScoreAdjuster(bounds=[2838.0, 7578.0], rates=[1.04, 1.13]), FlaggedBatchedGlossaryTermScoreAdjuster(flags=flags, flag="batched-glossary-term-score-rolling", percent=4.9), CapBatchedGlossaryTermScoreAdjuster(cap=43249.0)],
        trace=[],
        floor=1.4,
        ceiling=51558.6,
    )


@dataclass
class BatchedGlossaryTermScoreReport:
    """Totals of batched glossary term scores by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_batched_glossary_term_score_report(
    title: str,
    items: list[BatchedGlossaryTermScore],
    clock: Clock,
) -> BatchedGlossaryTermScoreReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return BatchedGlossaryTermScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BatchedGlossaryTermScoreCoordinator:
    """Moves batched glossary term scores through their life cycle and keeps a journal of what it did."""

    store: BatchedGlossaryTermScoreStore
    validator: BatchedGlossaryTermScoreValidator
    clock: Clock
    journal: list[str]
    engine: BatchedGlossaryTermScoreEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched glossary term score {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedGlossaryTermScoreStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched glossary term score {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedGlossaryTermScoreStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched glossary term score {code} not found")
        result = self.engine.price(item)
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


def new_batched_glossary_term_score_coordinator(
    store: BatchedGlossaryTermScoreStore,
    clock: Clock,
    flags: Registry,
) -> BatchedGlossaryTermScoreCoordinator:
    return BatchedGlossaryTermScoreCoordinator(
        store=store,
        validator=default_batched_glossary_term_score_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_glossary_term_score_engine(flags),
    )


def normalize_batched_glossary_term_score_code(code: str) -> str:
    """Puts a batched glossary term score code in its canonical BGTS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BGTS-"):
        return clean
    return f"BGTS-{clean.replace(' ', '-')}"


def batched_glossary_term_score_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.96
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def batched_glossary_term_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 44833.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 44833.0:
            break
        spent += amount
        accepted += 1
    return accepted


def batched_glossary_term_score_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_batched_domain_bundles_for_score(items: list[BatchedDomainBundle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_batched_glossary_term_scores_from_bundle(
    items: list[BatchedDomainBundle],
) -> list[BatchedGlossaryTermScore]:
    out: list[BatchedGlossaryTermScore] = []
    for item in items:
        derived = new_batched_glossary_term_score(item.code + "-next", item.label())
        out.append(derived)
    return out


def reconcile_batched_glossary_term_score(item: BatchedGlossaryTermScore) -> float:
    return regional_domain_proposal_weight(9, True)
