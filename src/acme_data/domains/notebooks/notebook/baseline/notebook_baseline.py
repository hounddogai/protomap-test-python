"""Notebook baselines: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class NotebookBaselineStatus(StrEnum):
    """Where a notebook baseline is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class NotebookBaseline:
    """The record of a notebook baseline and its current status."""

    code: str
    label: str
    null_ratio: float
    amount: float
    score: float
    external_ref: str
    margin: float
    status: NotebookBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case NotebookBaselineStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: NotebookBaselineStatus) -> bool:
        match self.status:
            case NotebookBaselineStatus.CREATED:
                match next_:
                    case NotebookBaselineStatus.PUBLISHED | NotebookBaselineStatus.RETIRED:
                        return True
                return False
            case NotebookBaselineStatus.VALIDATED:
                match next_:
                    case NotebookBaselineStatus.PUBLISHED | NotebookBaselineStatus.RETIRED:
                        return True
                return False
            case NotebookBaselineStatus.PUBLISHED:
                match next_:
                    case NotebookBaselineStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: NotebookBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"notebook baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_load(self) -> float:
        return round(self.amount * self.margin, 2)

    def copy(self) -> NotebookBaseline:
        return NotebookBaseline(
            code=self.code,
            label=self.label,
            null_ratio=self.null_ratio,
            amount=self.amount,
            score=self.score,
            external_ref=self.external_ref,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_notebook_baseline(code: str, label: str) -> NotebookBaseline:
    """Starts a notebook baseline in status created."""
    return NotebookBaseline(
        code=code,
        label=label,
        null_ratio=0.0,
        amount=0.0,
        score=0.0,
        external_ref="",
        margin=0.0,
        status=NotebookBaselineStatus.CREATED,
    )


class NotebookBaselineRule(Protocol):
    """A rule a notebook baseline must pass. Check returns its problems, or none."""

    def check(self, item: NotebookBaseline) -> list[str]: ...


@dataclass
class NotebookBaselineScoreRangeRule:
    min: float
    max: float

    def check(self, item: NotebookBaseline) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class NotebookBaselineNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: NotebookBaseline) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class NotebookBaselineAllowedCodeRule:
    allowed: list[str]

    def check(self, item: NotebookBaseline) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is blocked"]
        return []


@dataclass
class NotebookBaselineValidator:
    """Runs every rule of a notebook baseline."""

    rules: list[NotebookBaselineRule]

    def validate(self, item: NotebookBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: NotebookBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[NotebookBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_notebook_baseline_validator() -> NotebookBaselineValidator:
    return NotebookBaselineValidator(
        rules=[NotebookBaselineScoreRangeRule(min=6.5, max=2578.8), NotebookBaselineNullRatioRangeRule(min=2.9, max=4238.0), NotebookBaselineAllowedCodeRule(allowed=["pending", "default"])],
    )


class NotebookBaselineStore(Protocol):
    """Keeps notebook baselines by code."""

    def find(self, code: str) -> NotebookBaseline | None: ...

    def save(self, item: NotebookBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[NotebookBaseline]: ...


@dataclass
class MemoryNotebookBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, NotebookBaseline]
    order: list[str]

    def find(self, code: str) -> NotebookBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: NotebookBaseline) -> None:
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

    def list(self) -> list[NotebookBaseline]:
        out: list[NotebookBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_notebook_baseline_store() -> NotebookBaselineStore:
    return MemoryNotebookBaselineStore(items={}, order=[])


@dataclass
class CachedNotebookBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryNotebookBaselineStore
    entries: dict[str, NotebookBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> NotebookBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> NotebookBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: NotebookBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[NotebookBaseline]:
        return self.inner.list()


def new_cached_notebook_baseline_store(
    inner: MemoryNotebookBaselineStore,
    ttl: int,
    clock: Clock,
) -> NotebookBaselineStore:
    return CachedNotebookBaselineStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class NotebookBaselineQuery:
    """Selects notebook baselines. Empty fields match all."""

    label: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: NotebookBaseline) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[NotebookBaseline]) -> list[NotebookBaseline]:
        matched: list[NotebookBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_notebook_baselines(store: NotebookBaselineStore, query: NotebookBaselineQuery) -> list[NotebookBaseline]:
    return query.apply(store.list())


class NotebookBaselineModifier(Protocol):
    """One step of the notebook baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: NotebookBaseline, value: float) -> float: ...


@dataclass
class NotebookBaselineNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: NotebookBaseline, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class RoundingNotebookBaselineAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: NotebookBaseline, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumNotebookBaselineAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: NotebookBaseline, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapNotebookBaselineAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: NotebookBaseline, value: float) -> float:
        return min(value, self.cap)


@dataclass
class NotebookBaselineEngine:
    """Runs the notebook baseline steps in order and keeps a trace of each."""

    steps: list[NotebookBaselineModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: NotebookBaseline) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[NotebookBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_notebook_baseline_engine() -> NotebookBaselineEngine:
    return NotebookBaselineEngine(
        steps=[NotebookBaselineNullRatioOffsetAdjuster(weight=0.21), RoundingNotebookBaselineAdjuster(step=0.25), MinimumNotebookBaselineAdjuster(minimum=4.1), CapNotebookBaselineAdjuster(cap=35077.0)],
        trace=[],
        floor=4.9,
        ceiling=22112.3,
    )


@dataclass
class NotebookBaselineView:
    """How screens and exports show a notebook baseline."""

    code: str
    label: str
    null_ratio_text: str
    amount_text: str
    score: str
    external_ref_text: str
    margin: str
    status_label: str


def to_notebook_baseline_view(item: NotebookBaseline) -> NotebookBaselineView:
    return NotebookBaselineView(
        code=item.code,
        label=item.label,
        null_ratio_text=format(item.null_ratio, ".2f"),
        amount_text=format(item.amount, ".2f"),
        score=format(item.score, ".2f"),
        external_ref_text=truncate(item.external_ref, 40),
        margin=format(item.margin, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_notebook_baseline_views(items: list[NotebookBaseline]) -> list[NotebookBaselineView]:
    views: list[NotebookBaselineView] = []
    for item in items:
        views.append(to_notebook_baseline_view(item))
    return views


def sum_notebook_baseline_view(view: NotebookBaselineView) -> float:
    parsed_null_ratio = float(view.null_ratio_text)
    parsed_amount = float(view.amount_text)
    parsed_score = float(view.score)
    return parsed_null_ratio + parsed_amount + parsed_score


@dataclass
class NotebookBaselineService:
    """Moves notebook baselines through their life cycle and keeps a journal of what it did."""

    store: NotebookBaselineStore
    validator: NotebookBaselineValidator
    clock: Clock
    journal: list[str]
    engine: NotebookBaselineEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(NotebookBaselineStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(NotebookBaselineStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook baseline {code} not found")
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


def new_notebook_baseline_service(store: NotebookBaselineStore, clock: Clock) -> NotebookBaselineService:
    return NotebookBaselineService(
        store=store,
        validator=default_notebook_baseline_validator(),
        clock=clock,
        journal=[],
        engine=default_notebook_baseline_engine(),
    )


def merge_notebook_baseline_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def notebook_baseline_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 77663.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 77663.0:
            break
        spent += amount
        accepted += 1
    return accepted
