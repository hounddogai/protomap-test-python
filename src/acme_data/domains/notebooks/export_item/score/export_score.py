"""Export scores: the record, its validation rules, stores, calculation, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ExportScoreStatus(StrEnum):
    """Where a export score is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ExportScore:
    """The record of a export score and its current status."""

    code: str
    title: str
    bytes_scanned: int
    label: str
    sequence: int
    column: str
    category: str
    rate: float
    owner_team: str
    floor_value: float
    status: ExportScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExportScoreStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ExportScoreStatus) -> bool:
        match self.status:
            case ExportScoreStatus.DRAFT:
                match next_:
                    case ExportScoreStatus.PENDING:
                        return True
                return False
            case ExportScoreStatus.PENDING:
                return next_ == ExportScoreStatus.SUSPENDED
            case ExportScoreStatus.ACTIVE:
                return next_ == ExportScoreStatus.SUSPENDED or next_ == ExportScoreStatus.CLOSED
            case ExportScoreStatus.SUSPENDED:
                return next_ == ExportScoreStatus.CLOSED
        return False

    def move_to(self, next_: ExportScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"export score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_value(self) -> float:
        return round(float(self.sequence) - float(self.bytes_scanned), 2)

    def copy(self) -> ExportScore:
        return ExportScore(
            code=self.code,
            title=self.title,
            bytes_scanned=self.bytes_scanned,
            label=self.label,
            sequence=self.sequence,
            column=self.column,
            category=self.category,
            rate=self.rate,
            owner_team=self.owner_team,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_export_score(code: str, title: str) -> ExportScore:
    """Starts a export score in status draft."""
    return ExportScore(
        code=code,
        title=title,
        bytes_scanned=0,
        label="",
        sequence=0,
        column="",
        category="",
        rate=0.0,
        owner_team="",
        floor_value=0.0,
        status=ExportScoreStatus.DRAFT,
    )


class ExportScoreRule(Protocol):
    """A rule a export score must pass. Check returns its problems, or none."""

    def check(self, item: ExportScore) -> list[str]: ...


@dataclass
class ExportScoreTitleLengthRule:
    max_length: int

    def check(self, item: ExportScore) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExportScoreRequiredTitleRule:
    message: str

    def check(self, item: ExportScore) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ExportScoreBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: ExportScore) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExportScoreLabelLengthRule:
    max_length: int

    def check(self, item: ExportScore) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExportScoreColumnLengthRule:
    max_length: int

    def check(self, item: ExportScore) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExportScoreRequiredLabelRule:
    message: str

    def check(self, item: ExportScore) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ExportScoreValidator:
    """Runs every rule of a export score."""

    rules: list[ExportScoreRule]

    def validate(self, item: ExportScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExportScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExportScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_export_score_validator() -> ExportScoreValidator:
    return ExportScoreValidator(
        rules=[ExportScoreTitleLengthRule(max_length=1000), ExportScoreRequiredTitleRule(message="export score needs an entry"), ExportScoreBytesScannedRangeRule(min=64, max=3600), ExportScoreLabelLengthRule(max_length=1000), ExportScoreColumnLengthRule(max_length=3600), ExportScoreRequiredLabelRule(message="export score needs a value")],
    )


class ExportScoreStore(Protocol):
    """Keeps export scores by code."""

    def find(self, code: str) -> ExportScore | None: ...

    def save(self, item: ExportScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExportScore]: ...


@dataclass
class MemoryExportScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExportScore]
    order: list[str]

    def find(self, code: str) -> ExportScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExportScore) -> None:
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

    def list(self) -> list[ExportScore]:
        out: list[ExportScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_export_score_store() -> ExportScoreStore:
    return MemoryExportScoreStore(items={}, order=[])


@dataclass
class CachedExportScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExportScoreStore
    entries: dict[str, ExportScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExportScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExportScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExportScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExportScore]:
        return self.inner.list()


def new_cached_export_score_store(inner: MemoryExportScoreStore, ttl: int, clock: Clock) -> ExportScoreStore:
    return CachedExportScoreStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExportScoreQuery:
    """Selects export scores. Empty fields match all."""

    category: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExportScore) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExportScore]) -> list[ExportScore]:
        matched: list[ExportScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_export_scores(store: ExportScoreStore, query: ExportScoreQuery) -> list[ExportScore]:
    return query.apply(store.list())


class ExportScoreModifier(Protocol):
    """One step of the export score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExportScore, value: float) -> float: ...


@dataclass
class CategoryExportScoreAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: ExportScore, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ExportScoreRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: ExportScore, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class PercentExportScoreAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ExportScore, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ExportScoreEngine:
    """Runs the export score steps in order and keeps a trace of each."""

    steps: list[ExportScoreModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ExportScore) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExportScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_export_score_engine() -> ExportScoreEngine:
    return ExportScoreEngine(
        steps=[CategoryExportScoreAdjuster(factors={"south": 0.92}), ExportScoreRateOffsetAdjuster(weight=1.29), PercentExportScoreAdjuster(percent=8.1)],
        trace=[],
        floor=3.6,
        ceiling=66687.1,
    )


@dataclass
class ExportScoreView:
    """How screens and exports show a export score."""

    code: str
    title_text: str
    bytes_scanned: str
    label: str
    sequence: str
    column: str
    category_text: str
    rate_text: str
    owner_team_text: str
    floor_value_text: str
    status_label: str


def to_export_score_view(item: ExportScore) -> ExportScoreView:
    return ExportScoreView(
        code=item.code,
        title_text=item.title,
        bytes_scanned=str(item.bytes_scanned),
        label=truncate(item.label, 40),
        sequence=str(item.sequence),
        column=item.column,
        category_text=item.category,
        rate_text=format(item.rate, ".2f"),
        owner_team_text=item.owner_team,
        floor_value_text=format(item.floor_value, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_export_score_views(items: list[ExportScore]) -> list[ExportScoreView]:
    views: list[ExportScoreView] = []
    for item in items:
        views.append(to_export_score_view(item))
    return views


def sum_export_score_view(view: ExportScoreView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_sequence = int(view.sequence)
    parsed_rate = float(view.rate_text)
    return float(parsed_bytes_scanned) + float(parsed_sequence) + parsed_rate


@dataclass
class ExportScoreReport:
    """Totals of export scores by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_export_score_report(title: str, items: list[ExportScore], clock: Clock) -> ExportScoreReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return ExportScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ExportScoreManager:
    """Moves export scores through their life cycle and keeps a journal of what it did."""

    store: ExportScoreStore
    validator: ExportScoreValidator
    clock: Clock
    journal: list[str]
    engine: ExportScoreEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export score {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExportScoreStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export score {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExportScoreStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export score {code} not found")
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


def new_export_score_manager(store: ExportScoreStore, clock: Clock) -> ExportScoreManager:
    return ExportScoreManager(
        store=store,
        validator=default_export_score_validator(),
        clock=clock,
        journal=[],
        engine=default_export_score_engine(),
    )


def merge_export_score_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_export_score_code(code: str) -> str:
    """Puts a export score code in its canonical ES- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ES-"):
        return clean
    return f"ES-{clean.replace(' ', '-')}"
