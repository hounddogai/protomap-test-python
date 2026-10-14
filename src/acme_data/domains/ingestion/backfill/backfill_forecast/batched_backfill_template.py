"""Batched backfill templates: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class BatchedBackfillTemplateStatus(StrEnum):
    """Where a batched backfill template is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class BatchedBackfillTemplate:
    """One batched backfill template, with what the planners need to act on it."""

    code: str
    name: str
    model_id: str
    budget: float
    country: str
    revision: int
    column: str
    status: BatchedBackfillTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedBackfillTemplateStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: BatchedBackfillTemplateStatus) -> bool:
        match self.status:
            case BatchedBackfillTemplateStatus.NEW:
                return next_ == BatchedBackfillTemplateStatus.QUEUED
            case BatchedBackfillTemplateStatus.QUEUED:
                return next_ == BatchedBackfillTemplateStatus.RUNNING or next_ == BatchedBackfillTemplateStatus.FAILED
            case BatchedBackfillTemplateStatus.RUNNING:
                return next_ == BatchedBackfillTemplateStatus.DONE or next_ == BatchedBackfillTemplateStatus.FAILED
            case BatchedBackfillTemplateStatus.DONE:
                match next_:
                    case BatchedBackfillTemplateStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedBackfillTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched backfill template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'batched backfill template'} {self.code}"

    def effective_volume(self) -> float:
        return round(self.budget - float(self.revision), 2)

    def copy(self) -> BatchedBackfillTemplate:
        return BatchedBackfillTemplate(
            code=self.code,
            name=self.name,
            model_id=self.model_id,
            budget=self.budget,
            country=self.country,
            revision=self.revision,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_batched_backfill_template(code: str, name: str) -> BatchedBackfillTemplate:
    """Starts a batched backfill template in status new."""
    return BatchedBackfillTemplate(
        code=code,
        name=name,
        model_id="",
        budget=0.0,
        country="",
        revision=0,
        column="",
        status=BatchedBackfillTemplateStatus.NEW,
    )


class BatchedBackfillTemplateRule(Protocol):
    """A rule a batched backfill template must pass. Check returns its problems, or none."""

    def check(self, item: BatchedBackfillTemplate) -> list[str]: ...


@dataclass
class BatchedBackfillTemplateCodePrefixRule:
    prefix: str

    def check(self, item: BatchedBackfillTemplate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedBackfillTemplateBudgetRangeRule:
    min: float
    max: float

    def check(self, item: BatchedBackfillTemplate) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedBackfillTemplateRequiredCodeRule:
    message: str

    def check(self, item: BatchedBackfillTemplate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedBackfillTemplateRevisionRangeRule:
    min: int
    max: int

    def check(self, item: BatchedBackfillTemplate) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class BatchedBackfillTemplateValidator:
    """Runs every rule of a batched backfill template."""

    rules: list[BatchedBackfillTemplateRule]

    def validate(self, item: BatchedBackfillTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedBackfillTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedBackfillTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_backfill_template_validator() -> BatchedBackfillTemplateValidator:
    return BatchedBackfillTemplateValidator(
        rules=[BatchedBackfillTemplateCodePrefixRule(prefix="ACM"), BatchedBackfillTemplateBudgetRangeRule(min=0.4, max=341.9), BatchedBackfillTemplateRequiredCodeRule(message="batched backfill template needs an entry"), BatchedBackfillTemplateRevisionRangeRule(min=255, max=3600)],
    )


class BatchedBackfillTemplateStore(Protocol):
    """Keeps batched backfill templates by code."""

    def find(self, code: str) -> BatchedBackfillTemplate | None: ...

    def save(self, item: BatchedBackfillTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedBackfillTemplate]: ...


@dataclass
class MemoryBatchedBackfillTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedBackfillTemplate]
    order: list[str]

    def find(self, code: str) -> BatchedBackfillTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedBackfillTemplate) -> None:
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

    def list(self) -> list[BatchedBackfillTemplate]:
        out: list[BatchedBackfillTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_backfill_template_store() -> BatchedBackfillTemplateStore:
    return MemoryBatchedBackfillTemplateStore(items={}, order=[])


@dataclass
class CachedBatchedBackfillTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedBackfillTemplateStore
    entries: dict[str, BatchedBackfillTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedBackfillTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedBackfillTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedBackfillTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedBackfillTemplate]:
        return self.inner.list()


def new_cached_batched_backfill_template_store(
    inner: MemoryBatchedBackfillTemplateStore,
    ttl: int,
    clock: Clock,
) -> BatchedBackfillTemplateStore:
    return CachedBatchedBackfillTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedBackfillTemplateQuery:
    """Selects batched backfill templates. Empty fields match all."""

    country: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedBackfillTemplate) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedBackfillTemplate]) -> list[BatchedBackfillTemplate]:
        matched: list[BatchedBackfillTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_backfill_templates(
    store: BatchedBackfillTemplateStore,
    query: BatchedBackfillTemplateQuery,
) -> list[BatchedBackfillTemplate]:
    return query.apply(store.list())


class BatchedBackfillTemplateStep(Protocol):
    """One step of the batched backfill template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedBackfillTemplate, value: float) -> float: ...


@dataclass
class PercentBatchedBackfillTemplateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedBackfillTemplate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedBatchedBackfillTemplateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedBackfillTemplate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumBatchedBackfillTemplateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedBackfillTemplate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class BatchedBackfillTemplateEngine:
    """Runs the batched backfill template steps in order and keeps a trace of each."""

    steps: list[BatchedBackfillTemplateStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: BatchedBackfillTemplate) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[BatchedBackfillTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_batched_backfill_template_engine(flags: Registry) -> BatchedBackfillTemplateEngine:
    return BatchedBackfillTemplateEngine(
        steps=[PercentBatchedBackfillTemplateAdjuster(percent=3.9), FlaggedBatchedBackfillTemplateAdjuster(flags=flags, flag="batched-backfill-template-legacy", percent=5.3), MinimumBatchedBackfillTemplateAdjuster(minimum=26.6)],
        trace=[],
        floor=4.6,
        ceiling=3137.3,
    )


@dataclass
class BatchedBackfillTemplateWorkflow:
    """Moves batched backfill templates through their life cycle and keeps a journal of what it did."""

    store: BatchedBackfillTemplateStore
    validator: BatchedBackfillTemplateValidator
    clock: Clock
    journal: list[str]
    engine: BatchedBackfillTemplateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched backfill template {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedBackfillTemplateStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched backfill template {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedBackfillTemplateStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched backfill template {code} not found")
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


def new_batched_backfill_template_workflow(
    store: BatchedBackfillTemplateStore,
    clock: Clock,
    flags: Registry,
) -> BatchedBackfillTemplateWorkflow:
    return BatchedBackfillTemplateWorkflow(
        store=store,
        validator=default_batched_backfill_template_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_backfill_template_engine(flags),
    )


def batched_backfill_template_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def batched_backfill_template_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def merge_batched_backfill_template_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_batched_backfill_template(score: float) -> str:
    """Names the band a batched backfill template score falls in."""
    if score < 9.5:
        return "ok"
    if score < 95.6:
        return "elevated"
    return "watch"
