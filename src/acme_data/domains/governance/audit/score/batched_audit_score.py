"""Batched audit scores: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.retention.entry.adaptive_retention_threshold import (
    adaptive_retention_threshold_bucket,
)
from acme_data.domains.governance.retention.entry.retention_entry import RetentionEntry
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class BatchedAuditScoreStatus(StrEnum):
    """Where a batched audit score is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class BatchedAuditScore:
    """A batched audit score as the audit team keeps it."""

    code: str
    title: str
    priority: int
    amount: float
    accuracy: float
    ratio: float
    visible: bool
    locale: str
    discount: float
    duration_minutes: int
    status: BatchedAuditScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedAuditScoreStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: BatchedAuditScoreStatus) -> bool:
        match self.status:
            case BatchedAuditScoreStatus.IDLE:
                return next_ == BatchedAuditScoreStatus.READY or next_ == BatchedAuditScoreStatus.DRAINING
            case BatchedAuditScoreStatus.WARMING:
                match next_:
                    case BatchedAuditScoreStatus.DRAINING:
                        return True
                return False
            case BatchedAuditScoreStatus.READY:
                return next_ == BatchedAuditScoreStatus.STOPPED
            case BatchedAuditScoreStatus.DRAINING:
                match next_:
                    case BatchedAuditScoreStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedAuditScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched audit score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def adjusted_total(self) -> float:
        return round(self.ratio * self.amount, 2)

    def copy(self) -> BatchedAuditScore:
        return BatchedAuditScore(
            code=self.code,
            title=self.title,
            priority=self.priority,
            amount=self.amount,
            accuracy=self.accuracy,
            ratio=self.ratio,
            visible=self.visible,
            locale=self.locale,
            discount=self.discount,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_batched_audit_score(code: str, title: str) -> BatchedAuditScore:
    """Starts a batched audit score in status idle."""
    return BatchedAuditScore(
        code=code,
        title=title,
        priority=0,
        amount=0.0,
        accuracy=0.0,
        ratio=0.0,
        visible=False,
        locale="",
        discount=0.0,
        duration_minutes=0,
        status=BatchedAuditScoreStatus.IDLE,
    )


class BatchedAuditScoreRule(Protocol):
    """A rule a batched audit score must pass. Check returns its problems, or none."""

    def check(self, item: BatchedAuditScore) -> list[str]: ...


@dataclass
class BatchedAuditScoreAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: BatchedAuditScore) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedAuditScoreCodePrefixRule:
    prefix: str

    def check(self, item: BatchedAuditScore) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedAuditScoreRequiredTitleRule:
    message: str

    def check(self, item: BatchedAuditScore) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedAuditScoreValidator:
    """Runs every rule of a batched audit score."""

    rules: list[BatchedAuditScoreRule]

    def validate(self, item: BatchedAuditScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedAuditScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedAuditScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_audit_score_validator() -> BatchedAuditScoreValidator:
    return BatchedAuditScoreValidator(
        rules=[BatchedAuditScoreAccuracyRangeRule(min=3.1, max=262.5), BatchedAuditScoreCodePrefixRule(prefix="OPS"), BatchedAuditScoreRequiredTitleRule(message="batched audit score needs this field")],
    )


class BatchedAuditScoreStore(Protocol):
    """Keeps batched audit scores by code."""

    def find(self, code: str) -> BatchedAuditScore | None: ...

    def save(self, item: BatchedAuditScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedAuditScore]: ...


@dataclass
class MemoryBatchedAuditScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedAuditScore]
    order: list[str]

    def find(self, code: str) -> BatchedAuditScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedAuditScore) -> None:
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

    def list(self) -> list[BatchedAuditScore]:
        out: list[BatchedAuditScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_audit_score_store() -> BatchedAuditScoreStore:
    return MemoryBatchedAuditScoreStore(items={}, order=[])


@dataclass
class CachedBatchedAuditScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedAuditScoreStore
    entries: dict[str, BatchedAuditScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedAuditScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedAuditScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedAuditScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedAuditScore]:
        return self.inner.list()


def new_cached_batched_audit_score_store(
    inner: MemoryBatchedAuditScoreStore,
    ttl: int,
    clock: Clock,
) -> BatchedAuditScoreStore:
    return CachedBatchedAuditScoreStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BatchedAuditScoreQuery:
    """Selects batched audit scores. Empty fields match all."""

    locale: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedAuditScore) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedAuditScore]) -> list[BatchedAuditScore]:
        matched: list[BatchedAuditScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_audit_scores(
    store: BatchedAuditScoreStore,
    query: BatchedAuditScoreQuery,
) -> list[BatchedAuditScore]:
    return query.apply(store.list())


class BatchedAuditScoreAdjuster(Protocol):
    """One step of the batched audit score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedAuditScore, value: float) -> float: ...


@dataclass
class TieredBatchedAuditScoreAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedAuditScore, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedBatchedAuditScoreAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedAuditScore, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LocaleBatchedAuditScoreAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: BatchedAuditScore, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class BatchedAuditScoreAccuracyOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus accuracy times {self.weight}"

    def adjust(self, item: BatchedAuditScore, value: float) -> float:
        return value + item.accuracy * self.weight


@dataclass
class PercentBatchedAuditScoreAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedAuditScore, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BatchedAuditScoreEngine:
    """Runs the batched audit score steps in order and keeps a trace of each."""

    steps: list[BatchedAuditScoreAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: BatchedAuditScore) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedAuditScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_batched_audit_score_engine(flags: Registry) -> BatchedAuditScoreEngine:
    return BatchedAuditScoreEngine(
        steps=[TieredBatchedAuditScoreAdjuster(bounds=[1578.0, 5101.0, 8796.0], rates=[0.81, 0.94, 1.04]), FlaggedBatchedAuditScoreAdjuster(flags=flags, flag="batched-audit-score-scheduled", percent=-1.1), LocaleBatchedAuditScoreAdjuster(factors={"central": 1.1}), BatchedAuditScoreAccuracyOffsetAdjuster(weight=0.65), PercentBatchedAuditScoreAdjuster(percent=22.9)],
        trace=[],
        floor=3.6,
        ceiling=39246.4,
    )


@dataclass
class BatchedAuditScoreView:
    """How screens and exports show a batched audit score."""

    code: str
    title: str
    priority_text: str
    amount: str
    accuracy: str
    ratio_text: str
    visible: str
    locale: str
    discount: str
    duration_minutes: str
    status_label: str


def to_batched_audit_score_view(item: BatchedAuditScore) -> BatchedAuditScoreView:
    return BatchedAuditScoreView(
        code=item.code,
        title=truncate(item.title, 80),
        priority_text=str(item.priority),
        amount=format(item.amount, ".2f"),
        accuracy=format(item.accuracy, ".2f"),
        ratio_text=format(item.ratio, ".2f"),
        visible=f"{item.visible}",
        locale=item.locale,
        discount=format(item.discount, ".2f"),
        duration_minutes=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_batched_audit_score_views(items: list[BatchedAuditScore]) -> list[BatchedAuditScoreView]:
    views: list[BatchedAuditScoreView] = []
    for item in items:
        views.append(to_batched_audit_score_view(item))
    return views


def sum_batched_audit_score_view(view: BatchedAuditScoreView) -> float:
    parsed_priority = int(view.priority_text)
    parsed_amount = float(view.amount)
    parsed_accuracy = float(view.accuracy)
    return float(parsed_priority) + parsed_amount + parsed_accuracy


@dataclass
class BatchedAuditScoreDesk:
    """Moves batched audit scores through their life cycle and keeps a journal of what it did."""

    store: BatchedAuditScoreStore
    validator: BatchedAuditScoreValidator
    clock: Clock
    journal: list[str]
    engine: BatchedAuditScoreEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched audit score {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedAuditScoreStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched audit score {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedAuditScoreStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched audit score {code} not found")
        result = self.engine.evaluate(item)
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


def new_batched_audit_score_desk(
    store: BatchedAuditScoreStore,
    clock: Clock,
    flags: Registry,
) -> BatchedAuditScoreDesk:
    return BatchedAuditScoreDesk(
        store=store,
        validator=default_batched_audit_score_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_audit_score_engine(flags),
    )


def classify_batched_audit_score(score: float) -> str:
    """Names the band a batched audit score score falls in."""
    if score < 11.6:
        return "watch"
    if score < 36.0:
        return "elevated"
    if score < 63.5:
        return "low"
    if score < 83.2:
        return "critical"
    return "high"


def batched_audit_score_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def normalize_batched_audit_score_code(code: str) -> str:
    """Puts a batched audit score code in its canonical BAS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BAS-"):
        return clean
    return f"BAS-{clean.replace(' ', '-')}"


def summarize_retention_entries_for_score(items: list[RetentionEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_batched_audit_scores_from_entry(items: list[RetentionEntry]) -> list[BatchedAuditScore]:
    out: list[BatchedAuditScore] = []
    for item in items:
        derived = new_batched_audit_score(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def normalize_batched_audit_score(item: BatchedAuditScore) -> str:
    return adaptive_retention_threshold_bucket(item.adjusted_total())
