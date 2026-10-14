"""Fallback access request batches: the record, its validation rules, stores, calculation, views, reports, workflow,
and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class FallbackAccessRequestBatchStatus(StrEnum):
    """Where a fallback access request batch is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class FallbackAccessRequestBatch:
    """The record of a fallback access request batch and its current status."""

    code: str
    title: str
    budget: float
    locale: str
    currency: str
    maximum: float
    job_id: str
    status: FallbackAccessRequestBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackAccessRequestBatchStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: FallbackAccessRequestBatchStatus) -> bool:
        match self.status:
            case FallbackAccessRequestBatchStatus.IDLE:
                return next_ == FallbackAccessRequestBatchStatus.READY or next_ == FallbackAccessRequestBatchStatus.DRAINING
            case FallbackAccessRequestBatchStatus.WARMING:
                match next_:
                    case FallbackAccessRequestBatchStatus.DRAINING | FallbackAccessRequestBatchStatus.STOPPED:
                        return True
                return False
            case FallbackAccessRequestBatchStatus.READY:
                match next_:
                    case FallbackAccessRequestBatchStatus.DRAINING | FallbackAccessRequestBatchStatus.STOPPED:
                        return True
                return False
            case FallbackAccessRequestBatchStatus.DRAINING:
                return next_ == FallbackAccessRequestBatchStatus.STOPPED
        return False

    def move_to(self, next_: FallbackAccessRequestBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback access request batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_load(self) -> float:
        return round(self.maximum - self.budget, 2)

    def copy(self) -> FallbackAccessRequestBatch:
        return FallbackAccessRequestBatch(
            code=self.code,
            title=self.title,
            budget=self.budget,
            locale=self.locale,
            currency=self.currency,
            maximum=self.maximum,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_fallback_access_request_batch(code: str, title: str) -> FallbackAccessRequestBatch:
    """Starts a fallback access request batch in status idle."""
    return FallbackAccessRequestBatch(
        code=code,
        title=title,
        budget=0.0,
        locale="",
        currency="",
        maximum=0.0,
        job_id="",
        status=FallbackAccessRequestBatchStatus.IDLE,
    )


class FallbackAccessRequestBatchRule(Protocol):
    """A rule a fallback access request batch must pass. Check returns its problems, or none."""

    def check(self, item: FallbackAccessRequestBatch) -> list[str]: ...


@dataclass
class FallbackAccessRequestBatchLocaleLengthRule:
    max_length: int

    def check(self, item: FallbackAccessRequestBatch) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackAccessRequestBatchCodeLengthRule:
    max_length: int

    def check(self, item: FallbackAccessRequestBatch) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackAccessRequestBatchTitleLengthRule:
    max_length: int

    def check(self, item: FallbackAccessRequestBatch) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackAccessRequestBatchMaximumRangeRule:
    min: float
    max: float

    def check(self, item: FallbackAccessRequestBatch) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class FallbackAccessRequestBatchRequiredCodeRule:
    message: str

    def check(self, item: FallbackAccessRequestBatch) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackAccessRequestBatchCodePrefixRule:
    prefix: str

    def check(self, item: FallbackAccessRequestBatch) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackAccessRequestBatchValidator:
    """Runs every rule of a fallback access request batch."""

    rules: list[FallbackAccessRequestBatchRule]

    def validate(self, item: FallbackAccessRequestBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackAccessRequestBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackAccessRequestBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_access_request_batch_validator() -> FallbackAccessRequestBatchValidator:
    return FallbackAccessRequestBatchValidator(
        rules=[FallbackAccessRequestBatchLocaleLengthRule(max_length=32), FallbackAccessRequestBatchCodeLengthRule(max_length=3600), FallbackAccessRequestBatchTitleLengthRule(max_length=1000), FallbackAccessRequestBatchMaximumRangeRule(min=5.5, max=325.5), FallbackAccessRequestBatchRequiredCodeRule(message="fallback access request batch needs this field"), FallbackAccessRequestBatchCodePrefixRule(prefix="Q")],
    )


class FallbackAccessRequestBatchStore(Protocol):
    """Keeps fallback access request batches by code."""

    def find(self, code: str) -> FallbackAccessRequestBatch | None: ...

    def save(self, item: FallbackAccessRequestBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackAccessRequestBatch]: ...


@dataclass
class MemoryFallbackAccessRequestBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackAccessRequestBatch]
    order: list[str]

    def find(self, code: str) -> FallbackAccessRequestBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackAccessRequestBatch) -> None:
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

    def list(self) -> list[FallbackAccessRequestBatch]:
        out: list[FallbackAccessRequestBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_access_request_batch_store() -> FallbackAccessRequestBatchStore:
    return MemoryFallbackAccessRequestBatchStore(items={}, order=[])


@dataclass
class CachedFallbackAccessRequestBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackAccessRequestBatchStore
    entries: dict[str, FallbackAccessRequestBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackAccessRequestBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackAccessRequestBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackAccessRequestBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackAccessRequestBatch]:
        return self.inner.list()


def new_cached_fallback_access_request_batch_store(
    inner: MemoryFallbackAccessRequestBatchStore,
    ttl: int,
    clock: Clock,
) -> FallbackAccessRequestBatchStore:
    return CachedFallbackAccessRequestBatchStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackAccessRequestBatchQuery:
    """Selects fallback access request batches. Empty fields match all."""

    locale: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackAccessRequestBatch) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackAccessRequestBatch]) -> list[FallbackAccessRequestBatch]:
        matched: list[FallbackAccessRequestBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_access_request_batches(
    store: FallbackAccessRequestBatchStore,
    query: FallbackAccessRequestBatchQuery,
) -> list[FallbackAccessRequestBatch]:
    return query.apply(store.list())


class FallbackAccessRequestBatchStep(Protocol):
    """One step of the fallback access request batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackAccessRequestBatch, value: float) -> float: ...


@dataclass
class LocaleFallbackAccessRequestBatchAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: FallbackAccessRequestBatch, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentFallbackAccessRequestBatchAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackAccessRequestBatch, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedFallbackAccessRequestBatchAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackAccessRequestBatch, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumFallbackAccessRequestBatchAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackAccessRequestBatch, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FallbackAccessRequestBatchEngine:
    """Runs the fallback access request batch steps in order and keeps a trace of each."""

    steps: list[FallbackAccessRequestBatchStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: FallbackAccessRequestBatch) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackAccessRequestBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_fallback_access_request_batch_engine(flags: Registry) -> FallbackAccessRequestBatchEngine:
    return FallbackAccessRequestBatchEngine(
        steps=[LocaleFallbackAccessRequestBatchAdjuster(factors={"north": 0.88, "east": 0.89}), PercentFallbackAccessRequestBatchAdjuster(percent=14.8), FlaggedFallbackAccessRequestBatchAdjuster(flags=flags, flag="fallback-access-request-batch-adaptive", percent=9.6), MinimumFallbackAccessRequestBatchAdjuster(minimum=0.4)],
        trace=[],
        floor=0.0,
        ceiling=1652.4,
    )


@dataclass
class FallbackAccessRequestBatchView:
    """How screens and exports show a fallback access request batch."""

    code_text: str
    title: str
    budget_text: str
    locale_text: str
    currency: str
    maximum: str
    job_id_text: str
    status_label: str


def to_fallback_access_request_batch_view(item: FallbackAccessRequestBatch) -> FallbackAccessRequestBatchView:
    return FallbackAccessRequestBatchView(
        code_text=item.code,
        title=item.title,
        budget_text=format(item.budget, ".2f"),
        locale_text=item.locale,
        currency=item.currency,
        maximum=format(item.maximum, ".2f"),
        job_id_text=truncate(item.job_id, 80),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_access_request_batch_views(
    items: list[FallbackAccessRequestBatch],
) -> list[FallbackAccessRequestBatchView]:
    views: list[FallbackAccessRequestBatchView] = []
    for item in items:
        views.append(to_fallback_access_request_batch_view(item))
    return views


def sum_fallback_access_request_batch_view(view: FallbackAccessRequestBatchView) -> float:
    parsed_budget = float(view.budget_text)
    parsed_maximum = float(view.maximum)
    return parsed_budget + parsed_maximum


@dataclass
class FallbackAccessRequestBatchReport:
    """Totals of fallback access request batches by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_fallback_access_request_batch_report(
    title: str,
    items: list[FallbackAccessRequestBatch],
    clock: Clock,
) -> FallbackAccessRequestBatchReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_load()
        counts[key] = counts.get(key, 0) + 1
    return FallbackAccessRequestBatchReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackAccessRequestBatchManager:
    """Moves fallback access request batches through their life cycle and keeps a journal of what it did."""

    store: FallbackAccessRequestBatchStore
    validator: FallbackAccessRequestBatchValidator
    clock: Clock
    journal: list[str]
    engine: FallbackAccessRequestBatchEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback access request batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackAccessRequestBatchStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback access request batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackAccessRequestBatchStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback access request batch {code} not found")
        result = self.engine.run(item)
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


def new_fallback_access_request_batch_manager(
    store: FallbackAccessRequestBatchStore,
    clock: Clock,
    flags: Registry,
) -> FallbackAccessRequestBatchManager:
    return FallbackAccessRequestBatchManager(
        store=store,
        validator=default_fallback_access_request_batch_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_access_request_batch_engine(flags),
    )


def fallback_access_request_batch_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def normalize_fallback_access_request_batch_code(code: str) -> str:
    """Puts a fallback access request batch code in its canonical FARB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FARB-"):
        return clean
    return f"FARB-{clean.replace(' ', '-')}"


def fallback_access_request_batch_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.91
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def fallback_access_request_batch_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 83692.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 83692.0:
            break
        spent += amount
        accepted += 1
    return accepted
