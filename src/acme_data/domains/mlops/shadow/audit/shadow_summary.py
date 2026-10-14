"""Shadow summaries: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ShadowSummaryStatus(StrEnum):
    """Where a shadow summary is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ShadowSummary:
    """A shadow summary. Its code is unique within a tenant."""

    code: str
    name: str
    notes: str
    maximum: float
    quantity: int
    model_id: str
    weight: float
    status: ShadowSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ShadowSummaryStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ShadowSummaryStatus) -> bool:
        match self.status:
            case ShadowSummaryStatus.OPEN:
                match next_:
                    case ShadowSummaryStatus.IN_REVIEW:
                        return True
                return False
            case ShadowSummaryStatus.IN_REVIEW:
                return next_ == ShadowSummaryStatus.RESOLVED
            case ShadowSummaryStatus.RESOLVED:
                return next_ == ShadowSummaryStatus.REOPENED or next_ == ShadowSummaryStatus.ARCHIVED
            case ShadowSummaryStatus.REOPENED:
                match next_:
                    case ShadowSummaryStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ShadowSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"shadow summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def effective_exposure(self) -> float:
        return round(float(self.quantity) - self.maximum, 2)

    def copy(self) -> ShadowSummary:
        return ShadowSummary(
            code=self.code,
            name=self.name,
            notes=self.notes,
            maximum=self.maximum,
            quantity=self.quantity,
            model_id=self.model_id,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_shadow_summary(code: str, name: str) -> ShadowSummary:
    """Starts a shadow summary in status open."""
    return ShadowSummary(
        code=code,
        name=name,
        notes="",
        maximum=0.0,
        quantity=0,
        model_id="",
        weight=0.0,
        status=ShadowSummaryStatus.OPEN,
    )


class ShadowSummaryRule(Protocol):
    """A rule a shadow summary must pass. Check returns its problems, or none."""

    def check(self, item: ShadowSummary) -> list[str]: ...


@dataclass
class ShadowSummaryWeightRangeRule:
    min: float
    max: float

    def check(self, item: ShadowSummary) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ShadowSummaryNotesLengthRule:
    max_length: int

    def check(self, item: ShadowSummary) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ShadowSummaryMaximumRangeRule:
    min: float
    max: float

    def check(self, item: ShadowSummary) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ShadowSummaryRequiredModelIdRule:
    message: str

    def check(self, item: ShadowSummary) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ShadowSummaryValidator:
    """Runs every rule of a shadow summary."""

    rules: list[ShadowSummaryRule]

    def validate(self, item: ShadowSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ShadowSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ShadowSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_shadow_summary_validator() -> ShadowSummaryValidator:
    return ShadowSummaryValidator(
        rules=[ShadowSummaryWeightRangeRule(min=7.3, max=2039.6), ShadowSummaryNotesLengthRule(max_length=86400), ShadowSummaryMaximumRangeRule(min=9.3, max=2364.6), ShadowSummaryRequiredModelIdRule(message="shadow summary needs a value")],
    )


class ShadowSummaryStore(Protocol):
    """Keeps shadow summaries by code."""

    def find(self, code: str) -> ShadowSummary | None: ...

    def save(self, item: ShadowSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ShadowSummary]: ...


@dataclass
class MemoryShadowSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ShadowSummary]
    order: list[str]

    def find(self, code: str) -> ShadowSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ShadowSummary) -> None:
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

    def list(self) -> list[ShadowSummary]:
        out: list[ShadowSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_shadow_summary_store() -> ShadowSummaryStore:
    return MemoryShadowSummaryStore(items={}, order=[])


@dataclass
class CachedShadowSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryShadowSummaryStore
    entries: dict[str, ShadowSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ShadowSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ShadowSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ShadowSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ShadowSummary]:
        return self.inner.list()


def new_cached_shadow_summary_store(inner: MemoryShadowSummaryStore, ttl: int, clock: Clock) -> ShadowSummaryStore:
    return CachedShadowSummaryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ShadowSummaryQuery:
    """Selects shadow summaries. Empty fields match all."""

    name: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ShadowSummary) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ShadowSummary]) -> list[ShadowSummary]:
        matched: list[ShadowSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_shadow_summaries(store: ShadowSummaryStore, query: ShadowSummaryQuery) -> list[ShadowSummary]:
    return query.apply(store.list())


class ShadowSummaryModifier(Protocol):
    """One step of the shadow summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ShadowSummary, value: float) -> float: ...


@dataclass
class FlaggedShadowSummaryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ShadowSummary, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingShadowSummaryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ShadowSummary, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ShadowSummaryMaximumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus maximum times {self.weight}"

    def adjust(self, item: ShadowSummary, value: float) -> float:
        return value + item.maximum * self.weight


@dataclass
class ShadowSummaryEngine:
    """Runs the shadow summary steps in order and keeps a trace of each."""

    steps: list[ShadowSummaryModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ShadowSummary) -> float:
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

    def evaluate_all(self, items: list[ShadowSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_shadow_summary_engine(flags: Registry) -> ShadowSummaryEngine:
    return ShadowSummaryEngine(
        steps=[FlaggedShadowSummaryAdjuster(flags=flags, flag="shadow-summary-adaptive", percent=3.8), RoundingShadowSummaryAdjuster(step=5.0), ShadowSummaryMaximumOffsetAdjuster(weight=1.81)],
        trace=[],
        floor=3.8,
        ceiling=10793.2,
    )


@dataclass
class ShadowSummaryView:
    """How screens and exports show a shadow summary."""

    code: str
    name_text: str
    notes: str
    maximum_text: str
    quantity_text: str
    model_id: str
    weight: str
    status_label: str


def to_shadow_summary_view(item: ShadowSummary) -> ShadowSummaryView:
    return ShadowSummaryView(
        code=item.code,
        name_text=item.name,
        notes=item.notes,
        maximum_text=format(item.maximum, ".2f"),
        quantity_text=str(item.quantity),
        model_id=item.model_id,
        weight=format(item.weight, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_shadow_summary_views(items: list[ShadowSummary]) -> list[ShadowSummaryView]:
    views: list[ShadowSummaryView] = []
    for item in items:
        views.append(to_shadow_summary_view(item))
    return views


def sum_shadow_summary_view(view: ShadowSummaryView) -> float:
    parsed_maximum = float(view.maximum_text)
    parsed_quantity = int(view.quantity_text)
    parsed_weight = float(view.weight)
    return parsed_maximum + float(parsed_quantity) + parsed_weight


@dataclass
class ShadowSummaryReport:
    """Totals of shadow summaries by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_shadow_summary_report(title: str, items: list[ShadowSummary], clock: Clock) -> ShadowSummaryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return ShadowSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ShadowSummaryService:
    """Moves shadow summaries through their life cycle and keeps a journal of what it did."""

    store: ShadowSummaryStore
    validator: ShadowSummaryValidator
    clock: Clock
    journal: list[str]
    engine: ShadowSummaryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(ShadowSummaryStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ShadowSummaryStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow summary {code} not found")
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


def new_shadow_summary_service(store: ShadowSummaryStore, clock: Clock, flags: Registry) -> ShadowSummaryService:
    return ShadowSummaryService(
        store=store,
        validator=default_shadow_summary_validator(),
        clock=clock,
        journal=[],
        engine=default_shadow_summary_engine(flags),
    )


def shadow_summary_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def classify_shadow_summary(score: float) -> str:
    """Names the band a shadow summary score falls in."""
    if score < 11.8:
        return "medium"
    if score < 81.8:
        return "high"
    if score < 96.5:
        return "low"
    return "elevated"


def shadow_summary_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.92
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_shadow_summary_code(code: str) -> str:
    """Puts a shadow summary code in its canonical SS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SS-"):
        return clean
    return f"SS-{clean.replace(' ', '-')}"
