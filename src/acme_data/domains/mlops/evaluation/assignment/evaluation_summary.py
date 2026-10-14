"""Evaluation summaries: the record, its validation rules, stores, calculation, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.rollback.draft.lenient_rollback_draft import LenientRollbackDraft
from acme_data.domains.mlops.rollback.draft.rollback_digest import rollback_digest_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class EvaluationSummaryStatus(StrEnum):
    """Where a evaluation summary is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class EvaluationSummary:
    """A evaluation summary as the evaluation team keeps it."""

    code: str
    title: str
    bytes_scanned: int
    archived: bool
    tags: list[str]
    freshness_hours: int
    status: EvaluationSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case EvaluationSummaryStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: EvaluationSummaryStatus) -> bool:
        match self.status:
            case EvaluationSummaryStatus.NEW:
                return next_ == EvaluationSummaryStatus.DONE or next_ == EvaluationSummaryStatus.FAILED
            case EvaluationSummaryStatus.QUEUED:
                match next_:
                    case EvaluationSummaryStatus.RUNNING:
                        return True
                return False
            case EvaluationSummaryStatus.RUNNING:
                return next_ == EvaluationSummaryStatus.DONE or next_ == EvaluationSummaryStatus.FAILED
            case EvaluationSummaryStatus.DONE:
                match next_:
                    case EvaluationSummaryStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: EvaluationSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"evaluation summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_value(self) -> float:
        return round(float(self.freshness_hours) * float(self.bytes_scanned), 2)

    def copy(self) -> EvaluationSummary:
        return EvaluationSummary(
            code=self.code,
            title=self.title,
            bytes_scanned=self.bytes_scanned,
            archived=self.archived,
            tags=self.tags,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_evaluation_summary(code: str, title: str) -> EvaluationSummary:
    """Starts a evaluation summary in status new."""
    return EvaluationSummary(
        code=code,
        title=title,
        bytes_scanned=0,
        archived=False,
        tags=[],
        freshness_hours=0,
        status=EvaluationSummaryStatus.NEW,
    )


class EvaluationSummaryRule(Protocol):
    """A rule a evaluation summary must pass. Check returns its problems, or none."""

    def check(self, item: EvaluationSummary) -> list[str]: ...


@dataclass
class EvaluationSummaryCodeLengthRule:
    max_length: int

    def check(self, item: EvaluationSummary) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class EvaluationSummaryRequiredTitleRule:
    message: str

    def check(self, item: EvaluationSummary) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class EvaluationSummaryArchivedGuardRule:
    limit: int

    def check(self, item: EvaluationSummary) -> list[str]:
        if item.archived and item.bytes_scanned > self.limit:
            return [f"bytes scanned {item.bytes_scanned} exceeds {self.limit} while archived"]
        return []


@dataclass
class EvaluationSummaryAllowedTitleRule:
    allowed: list[str]

    def check(self, item: EvaluationSummary) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is blocked"]
        return []


@dataclass
class EvaluationSummaryValidator:
    """Runs every rule of a evaluation summary."""

    rules: list[EvaluationSummaryRule]

    def validate(self, item: EvaluationSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: EvaluationSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[EvaluationSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_evaluation_summary_validator() -> EvaluationSummaryValidator:
    return EvaluationSummaryValidator(
        rules=[EvaluationSummaryCodeLengthRule(max_length=80), EvaluationSummaryRequiredTitleRule(message="evaluation summary needs an entry"), EvaluationSummaryArchivedGuardRule(limit=120), EvaluationSummaryAllowedTitleRule(allowed=["default", "seasonal"])],
    )


class EvaluationSummaryStore(Protocol):
    """Keeps evaluation summaries by code."""

    def find(self, code: str) -> EvaluationSummary | None: ...

    def save(self, item: EvaluationSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[EvaluationSummary]: ...


@dataclass
class MemoryEvaluationSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, EvaluationSummary]
    order: list[str]

    def find(self, code: str) -> EvaluationSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: EvaluationSummary) -> None:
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

    def list(self) -> list[EvaluationSummary]:
        out: list[EvaluationSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_evaluation_summary_store() -> EvaluationSummaryStore:
    return MemoryEvaluationSummaryStore(items={}, order=[])


@dataclass
class CachedEvaluationSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryEvaluationSummaryStore
    entries: dict[str, EvaluationSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> EvaluationSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> EvaluationSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: EvaluationSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[EvaluationSummary]:
        return self.inner.list()


def new_cached_evaluation_summary_store(
    inner: MemoryEvaluationSummaryStore,
    ttl: int,
    clock: Clock,
) -> EvaluationSummaryStore:
    return CachedEvaluationSummaryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class EvaluationSummaryQuery:
    """Selects evaluation summaries. Empty fields match all."""

    title: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: EvaluationSummary) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[EvaluationSummary]) -> list[EvaluationSummary]:
        matched: list[EvaluationSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_evaluation_summaries(
    store: EvaluationSummaryStore,
    query: EvaluationSummaryQuery,
) -> list[EvaluationSummary]:
    return query.apply(store.list())


class EvaluationSummaryFactor(Protocol):
    """One step of the evaluation summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: EvaluationSummary, value: float) -> float: ...


@dataclass
class TieredEvaluationSummaryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: EvaluationSummary, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TitleEvaluationSummaryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: EvaluationSummary, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class EvaluationSummaryFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: EvaluationSummary, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class FlaggedEvaluationSummaryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: EvaluationSummary, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapEvaluationSummaryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: EvaluationSummary, value: float) -> float:
        return min(value, self.cap)


@dataclass
class EvaluationSummaryEngine:
    """Runs the evaluation summary steps in order and keeps a trace of each."""

    steps: list[EvaluationSummaryFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: EvaluationSummary) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[EvaluationSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_evaluation_summary_engine(flags: Registry) -> EvaluationSummaryEngine:
    return EvaluationSummaryEngine(
        steps=[TieredEvaluationSummaryAdjuster(bounds=[844.0, 6685.0], rates=[1.17, 1.07]), TitleEvaluationSummaryAdjuster(factors={"west": 0.74}), EvaluationSummaryFreshnessHoursOffsetAdjuster(weight=0.81), FlaggedEvaluationSummaryAdjuster(flags=flags, flag="evaluation-summary-legacy", percent=-4.0), CapEvaluationSummaryAdjuster(cap=1635.0)],
        trace=[],
        floor=3.5,
        ceiling=80072.3,
    )


@dataclass
class EvaluationSummaryWorkflow:
    """Moves evaluation summaries through their life cycle and keeps a journal of what it did."""

    store: EvaluationSummaryStore
    validator: EvaluationSummaryValidator
    clock: Clock
    journal: list[str]
    engine: EvaluationSummaryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"evaluation summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(EvaluationSummaryStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"evaluation summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(EvaluationSummaryStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"evaluation summary {code} not found")
        result = self.engine.compute(item)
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


def new_evaluation_summary_workflow(
    store: EvaluationSummaryStore,
    clock: Clock,
    flags: Registry,
) -> EvaluationSummaryWorkflow:
    return EvaluationSummaryWorkflow(
        store=store,
        validator=default_evaluation_summary_validator(),
        clock=clock,
        journal=[],
        engine=default_evaluation_summary_engine(flags),
    )


def merge_evaluation_summary_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def evaluation_summary_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 11826.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 11826.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_lenient_rollback_drafts_for_summary(items: list[LenientRollbackDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_evaluation_summaries_from_draft(items: list[LenientRollbackDraft]) -> list[EvaluationSummary]:
    out: list[EvaluationSummary] = []
    for item in items:
        derived = new_evaluation_summary(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def allocate_evaluation_summary(item: EvaluationSummary) -> float:
    return rollback_digest_weight(5, True)
