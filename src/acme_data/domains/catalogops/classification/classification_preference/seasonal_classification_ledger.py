"""Seasonal classification ledgers: the record, its validation rules, stores, calculation, views, reports, workflow,
and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SeasonalClassificationLedgerStatus(StrEnum):
    """Where a seasonal classification ledger is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class SeasonalClassificationLedger:
    """One seasonal classification ledger, with what the planners need to act on it."""

    code: str
    title: str
    threshold: float
    model_id: str
    archived: bool
    status: SeasonalClassificationLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalClassificationLedgerStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: SeasonalClassificationLedgerStatus) -> bool:
        match self.status:
            case SeasonalClassificationLedgerStatus.CREATED:
                return next_ == SeasonalClassificationLedgerStatus.RETIRED
            case SeasonalClassificationLedgerStatus.VALIDATED:
                return next_ == SeasonalClassificationLedgerStatus.RETIRED
            case SeasonalClassificationLedgerStatus.PUBLISHED:
                return next_ == SeasonalClassificationLedgerStatus.RETIRED
        return False

    def move_to(self, next_: SeasonalClassificationLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal classification ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'seasonal classification ledger'} {self.code}"

    def measured_value(self) -> float:
        return self.threshold

    def copy(self) -> SeasonalClassificationLedger:
        return SeasonalClassificationLedger(
            code=self.code,
            title=self.title,
            threshold=self.threshold,
            model_id=self.model_id,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_seasonal_classification_ledger(code: str, title: str) -> SeasonalClassificationLedger:
    """Starts a seasonal classification ledger in status created."""
    return SeasonalClassificationLedger(
        code=code,
        title=title,
        threshold=0.0,
        model_id="",
        archived=False,
        status=SeasonalClassificationLedgerStatus.CREATED,
    )


class SeasonalClassificationLedgerRule(Protocol):
    """A rule a seasonal classification ledger must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalClassificationLedger) -> list[str]: ...


@dataclass
class SeasonalClassificationLedgerCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalClassificationLedger) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalClassificationLedgerModelIdLengthRule:
    max_length: int

    def check(self, item: SeasonalClassificationLedger) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalClassificationLedgerAllowedCodeRule:
    allowed: list[str]

    def check(self, item: SeasonalClassificationLedger) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is unknown"]
        return []


@dataclass
class SeasonalClassificationLedgerValidator:
    """Runs every rule of a seasonal classification ledger."""

    rules: list[SeasonalClassificationLedgerRule]

    def validate(self, item: SeasonalClassificationLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalClassificationLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalClassificationLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_classification_ledger_validator() -> SeasonalClassificationLedgerValidator:
    return SeasonalClassificationLedgerValidator(
        rules=[SeasonalClassificationLedgerCodeLengthRule(max_length=3600), SeasonalClassificationLedgerModelIdLengthRule(max_length=1000), SeasonalClassificationLedgerAllowedCodeRule(allowed=[])],
    )


class SeasonalClassificationLedgerStore(Protocol):
    """Keeps seasonal classification ledgers by code."""

    def find(self, code: str) -> SeasonalClassificationLedger | None: ...

    def save(self, item: SeasonalClassificationLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalClassificationLedger]: ...


@dataclass
class MemorySeasonalClassificationLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalClassificationLedger]
    order: list[str]

    def find(self, code: str) -> SeasonalClassificationLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalClassificationLedger) -> None:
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

    def list(self) -> list[SeasonalClassificationLedger]:
        out: list[SeasonalClassificationLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_classification_ledger_store() -> SeasonalClassificationLedgerStore:
    return MemorySeasonalClassificationLedgerStore(items={}, order=[])


@dataclass
class CachedSeasonalClassificationLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalClassificationLedgerStore
    entries: dict[str, SeasonalClassificationLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalClassificationLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalClassificationLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalClassificationLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalClassificationLedger]:
        return self.inner.list()


def new_cached_seasonal_classification_ledger_store(
    inner: MemorySeasonalClassificationLedgerStore,
    ttl: int,
    clock: Clock,
) -> SeasonalClassificationLedgerStore:
    return CachedSeasonalClassificationLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalClassificationLedgerQuery:
    """Selects seasonal classification ledgers. Empty fields match all."""

    title: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalClassificationLedger) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalClassificationLedger]) -> list[SeasonalClassificationLedger]:
        matched: list[SeasonalClassificationLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_classification_ledgers(
    store: SeasonalClassificationLedgerStore,
    query: SeasonalClassificationLedgerQuery,
) -> list[SeasonalClassificationLedger]:
    return query.apply(store.list())


class SeasonalClassificationLedgerModifier(Protocol):
    """One step of the seasonal classification ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalClassificationLedger, value: float) -> float: ...


@dataclass
class MinimumSeasonalClassificationLedgerAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalClassificationLedger, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SeasonalClassificationLedgerThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: SeasonalClassificationLedger, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class TitleSeasonalClassificationLedgerAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: SeasonalClassificationLedger, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapSeasonalClassificationLedgerAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalClassificationLedger, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingSeasonalClassificationLedgerAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalClassificationLedger, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SeasonalClassificationLedgerEngine:
    """Runs the seasonal classification ledger steps in order and keeps a trace of each."""

    steps: list[SeasonalClassificationLedgerModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SeasonalClassificationLedger) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalClassificationLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_seasonal_classification_ledger_engine() -> SeasonalClassificationLedgerEngine:
    return SeasonalClassificationLedgerEngine(
        steps=[MinimumSeasonalClassificationLedgerAdjuster(minimum=35.7), SeasonalClassificationLedgerThresholdOffsetAdjuster(weight=0.57), TitleSeasonalClassificationLedgerAdjuster(factors={"north": 1.39, "west": 0.99}), CapSeasonalClassificationLedgerAdjuster(cap=24989.0), RoundingSeasonalClassificationLedgerAdjuster(step=0.1)],
        trace=[],
        floor=2.8,
        ceiling=86257.8,
    )


@dataclass
class SeasonalClassificationLedgerView:
    """How screens and exports show a seasonal classification ledger."""

    code: str
    title: str
    threshold_text: str
    model_id: str
    archived: str
    status_label: str


def to_seasonal_classification_ledger_view(item: SeasonalClassificationLedger) -> SeasonalClassificationLedgerView:
    return SeasonalClassificationLedgerView(
        code=truncate(item.code, 80),
        title=item.title,
        threshold_text=format(item.threshold, ".2f"),
        model_id=item.model_id,
        archived=f"{item.archived}",
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_classification_ledger_views(
    items: list[SeasonalClassificationLedger],
) -> list[SeasonalClassificationLedgerView]:
    views: list[SeasonalClassificationLedgerView] = []
    for item in items:
        views.append(to_seasonal_classification_ledger_view(item))
    return views


def sum_seasonal_classification_ledger_view(view: SeasonalClassificationLedgerView) -> float:
    parsed_threshold = float(view.threshold_text)
    return parsed_threshold


@dataclass
class SeasonalClassificationLedgerReport:
    """Totals of seasonal classification ledgers by title."""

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


def build_seasonal_classification_ledger_report(
    title: str,
    items: list[SeasonalClassificationLedger],
    clock: Clock,
) -> SeasonalClassificationLedgerReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return SeasonalClassificationLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SeasonalClassificationLedgerManager:
    """Moves seasonal classification ledgers through their life cycle and keeps a journal of what it did."""

    store: SeasonalClassificationLedgerStore
    validator: SeasonalClassificationLedgerValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalClassificationLedgerEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal classification ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalClassificationLedgerStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal classification ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalClassificationLedgerStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal classification ledger {code} not found")
        result = self.engine.compute(item)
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


def new_seasonal_classification_ledger_manager(
    store: SeasonalClassificationLedgerStore,
    clock: Clock,
) -> SeasonalClassificationLedgerManager:
    return SeasonalClassificationLedgerManager(
        store=store,
        validator=default_seasonal_classification_ledger_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_classification_ledger_engine(),
    )


def probe_seasonal_classification_ledger() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-classification-ledger")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def seasonal_classification_ledger_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def normalize_seasonal_classification_ledger_code(code: str) -> str:
    """Puts a seasonal classification ledger code in its canonical SCL- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SCL-"):
        return clean
    return f"SCL-{clean.replace(' ', '-')}"
