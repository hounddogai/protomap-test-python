"""Evaluation drafts: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class EvaluationDraftStatus(StrEnum):
    """Where a evaluation draft is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class EvaluationDraft:
    """The record of a evaluation draft and its current status."""

    code: str
    name: str
    label: str
    partition: str
    unit: str
    grace_days: int
    currency: str
    schema_version: int
    status: EvaluationDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case EvaluationDraftStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: EvaluationDraftStatus) -> bool:
        match self.status:
            case EvaluationDraftStatus.NEW:
                match next_:
                    case EvaluationDraftStatus.RUNNING | EvaluationDraftStatus.DONE:
                        return True
                return False
            case EvaluationDraftStatus.QUEUED:
                return next_ == EvaluationDraftStatus.DONE
            case EvaluationDraftStatus.RUNNING:
                match next_:
                    case EvaluationDraftStatus.FAILED:
                        return True
                return False
            case EvaluationDraftStatus.DONE:
                match next_:
                    case EvaluationDraftStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: EvaluationDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"evaluation draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.name}"

    def adjusted_volume(self) -> float:
        return round(float(self.schema_version) * float(self.grace_days), 2)

    def copy(self) -> EvaluationDraft:
        return EvaluationDraft(
            code=self.code,
            name=self.name,
            label=self.label,
            partition=self.partition,
            unit=self.unit,
            grace_days=self.grace_days,
            currency=self.currency,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_evaluation_draft(code: str, name: str) -> EvaluationDraft:
    """Starts a evaluation draft in status new."""
    return EvaluationDraft(
        code=code,
        name=name,
        label="",
        partition="",
        unit="",
        grace_days=0,
        currency="",
        schema_version=0,
        status=EvaluationDraftStatus.NEW,
    )


class EvaluationDraftRule(Protocol):
    """A rule a evaluation draft must pass. Check returns its problems, or none."""

    def check(self, item: EvaluationDraft) -> list[str]: ...


@dataclass
class EvaluationDraftCodePrefixRule:
    prefix: str

    def check(self, item: EvaluationDraft) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class EvaluationDraftRequiredCodeRule:
    message: str

    def check(self, item: EvaluationDraft) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class EvaluationDraftRequiredPartitionRule:
    message: str

    def check(self, item: EvaluationDraft) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class EvaluationDraftValidator:
    """Runs every rule of a evaluation draft."""

    rules: list[EvaluationDraftRule]

    def validate(self, item: EvaluationDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: EvaluationDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[EvaluationDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_evaluation_draft_validator() -> EvaluationDraftValidator:
    return EvaluationDraftValidator(
        rules=[EvaluationDraftCodePrefixRule(prefix="ACM"), EvaluationDraftRequiredCodeRule(message="evaluation draft needs an entry"), EvaluationDraftRequiredPartitionRule(message="evaluation draft needs a value")],
    )


class EvaluationDraftStore(Protocol):
    """Keeps evaluation drafts by code."""

    def find(self, code: str) -> EvaluationDraft | None: ...

    def save(self, item: EvaluationDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[EvaluationDraft]: ...


@dataclass
class MemoryEvaluationDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, EvaluationDraft]
    order: list[str]

    def find(self, code: str) -> EvaluationDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: EvaluationDraft) -> None:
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

    def list(self) -> list[EvaluationDraft]:
        out: list[EvaluationDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_evaluation_draft_store() -> EvaluationDraftStore:
    return MemoryEvaluationDraftStore(items={}, order=[])


@dataclass
class CachedEvaluationDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryEvaluationDraftStore
    entries: dict[str, EvaluationDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> EvaluationDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> EvaluationDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: EvaluationDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[EvaluationDraft]:
        return self.inner.list()


def new_cached_evaluation_draft_store(
    inner: MemoryEvaluationDraftStore,
    ttl: int,
    clock: Clock,
) -> EvaluationDraftStore:
    return CachedEvaluationDraftStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class EvaluationDraftQuery:
    """Selects evaluation drafts. Empty fields match all."""

    unit: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: EvaluationDraft) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[EvaluationDraft]) -> list[EvaluationDraft]:
        matched: list[EvaluationDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_evaluation_drafts(store: EvaluationDraftStore, query: EvaluationDraftQuery) -> list[EvaluationDraft]:
    return query.apply(store.list())


class EvaluationDraftAdjuster(Protocol):
    """One step of the evaluation draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: EvaluationDraft, value: float) -> float: ...


@dataclass
class MinimumEvaluationDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: EvaluationDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredEvaluationDraftAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: EvaluationDraft, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class UnitEvaluationDraftAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: EvaluationDraft, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentEvaluationDraftAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: EvaluationDraft, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedEvaluationDraftAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: EvaluationDraft, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingEvaluationDraftAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: EvaluationDraft, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class EvaluationDraftEngine:
    """Runs the evaluation draft steps in order and keeps a trace of each."""

    steps: list[EvaluationDraftAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: EvaluationDraft) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[EvaluationDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_evaluation_draft_engine(flags: Registry) -> EvaluationDraftEngine:
    return EvaluationDraftEngine(
        steps=[MinimumEvaluationDraftAdjuster(minimum=45.2), TieredEvaluationDraftAdjuster(bounds=[3666.0, 4947.0, 9578.0], rates=[0.96, 1.12, 1.07]), UnitEvaluationDraftAdjuster(factors={"retail": 0.84}), PercentEvaluationDraftAdjuster(percent=-13.6), FlaggedEvaluationDraftAdjuster(flags=flags, flag="evaluation-draft-fallback", percent=-4.4), RoundingEvaluationDraftAdjuster(step=1.0)],
        trace=[],
        floor=4.7,
        ceiling=3287.6,
    )


@dataclass
class EvaluationDraftView:
    """How screens and exports show a evaluation draft."""

    code_text: str
    name_text: str
    label_text: str
    partition: str
    unit: str
    grace_days: str
    currency_text: str
    schema_version_text: str
    status_label: str


def to_evaluation_draft_view(item: EvaluationDraft) -> EvaluationDraftView:
    return EvaluationDraftView(
        code_text=item.code,
        name_text=item.name,
        label_text=item.label,
        partition=item.partition,
        unit=item.unit,
        grace_days=str(item.grace_days),
        currency_text=item.currency,
        schema_version_text=str(item.schema_version),
        status_label=f"{item.status}".upper(),
    )


def to_evaluation_draft_views(items: list[EvaluationDraft]) -> list[EvaluationDraftView]:
    views: list[EvaluationDraftView] = []
    for item in items:
        views.append(to_evaluation_draft_view(item))
    return views


def sum_evaluation_draft_view(view: EvaluationDraftView) -> float:
    parsed_grace_days = int(view.grace_days)
    parsed_schema_version = int(view.schema_version_text)
    return float(parsed_grace_days) + float(parsed_schema_version)


@dataclass
class EvaluationDraftManager:
    """Moves evaluation drafts through their life cycle and keeps a journal of what it did."""

    store: EvaluationDraftStore
    validator: EvaluationDraftValidator
    clock: Clock
    journal: list[str]
    engine: EvaluationDraftEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"evaluation draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(EvaluationDraftStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"evaluation draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(EvaluationDraftStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"evaluation draft {code} not found")
        result = self.engine.evaluate(item)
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


def new_evaluation_draft_manager(
    store: EvaluationDraftStore,
    clock: Clock,
    flags: Registry,
) -> EvaluationDraftManager:
    return EvaluationDraftManager(
        store=store,
        validator=default_evaluation_draft_validator(),
        clock=clock,
        journal=[],
        engine=default_evaluation_draft_engine(flags),
    )


def classify_evaluation_draft(score: float) -> str:
    """Names the band a evaluation draft score falls in."""
    if score < 50.3:
        return "low"
    if score < 88.7:
        return "high"
    return "watch"


def evaluation_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.04
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_evaluation_draft_code(code: str) -> str:
    """Puts a evaluation draft code in its canonical ED- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ED-"):
        return clean
    return f"ED-{clean.replace(' ', '-')}"


def evaluation_draft_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60
