"""Pending glossary term scores: the record, its validation rules, stores, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingGlossaryTermScoreStatus(StrEnum):
    """Where a pending glossary term score is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PendingGlossaryTermScore:
    """A pending glossary term score. Its code is unique within a tenant."""

    code: str
    title: str
    weight: float
    channel: str
    watermark: int
    freshness_hours: int
    segment: str
    retries: int
    status: PendingGlossaryTermScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingGlossaryTermScoreStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PendingGlossaryTermScoreStatus) -> bool:
        match self.status:
            case PendingGlossaryTermScoreStatus.PLANNED:
                return next_ == PendingGlossaryTermScoreStatus.CANCELLED
            case PendingGlossaryTermScoreStatus.SCHEDULED:
                match next_:
                    case PendingGlossaryTermScoreStatus.IN_PROGRESS | PendingGlossaryTermScoreStatus.COMPLETED:
                        return True
                return False
            case PendingGlossaryTermScoreStatus.IN_PROGRESS:
                match next_:
                    case PendingGlossaryTermScoreStatus.COMPLETED:
                        return True
                return False
            case PendingGlossaryTermScoreStatus.COMPLETED:
                match next_:
                    case PendingGlossaryTermScoreStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingGlossaryTermScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending glossary term score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def adjusted_total(self) -> float:
        return round(self.weight - float(self.freshness_hours), 2)

    def copy(self) -> PendingGlossaryTermScore:
        return PendingGlossaryTermScore(
            code=self.code,
            title=self.title,
            weight=self.weight,
            channel=self.channel,
            watermark=self.watermark,
            freshness_hours=self.freshness_hours,
            segment=self.segment,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_pending_glossary_term_score(code: str, title: str) -> PendingGlossaryTermScore:
    """Starts a pending glossary term score in status planned."""
    return PendingGlossaryTermScore(
        code=code,
        title=title,
        weight=0.0,
        channel="",
        watermark=0,
        freshness_hours=0,
        segment="",
        retries=0,
        status=PendingGlossaryTermScoreStatus.PLANNED,
    )


class PendingGlossaryTermScoreRule(Protocol):
    """A rule a pending glossary term score must pass. Check returns its problems, or none."""

    def check(self, item: PendingGlossaryTermScore) -> list[str]: ...


@dataclass
class PendingGlossaryTermScoreWeightRangeRule:
    min: float
    max: float

    def check(self, item: PendingGlossaryTermScore) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingGlossaryTermScoreChannelLengthRule:
    max_length: int

    def check(self, item: PendingGlossaryTermScore) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingGlossaryTermScoreCodeLengthRule:
    max_length: int

    def check(self, item: PendingGlossaryTermScore) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingGlossaryTermScoreValidator:
    """Runs every rule of a pending glossary term score."""

    rules: list[PendingGlossaryTermScoreRule]

    def validate(self, item: PendingGlossaryTermScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingGlossaryTermScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingGlossaryTermScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_glossary_term_score_validator() -> PendingGlossaryTermScoreValidator:
    return PendingGlossaryTermScoreValidator(
        rules=[PendingGlossaryTermScoreWeightRangeRule(min=0.1, max=2919.4), PendingGlossaryTermScoreChannelLengthRule(max_length=64), PendingGlossaryTermScoreCodeLengthRule(max_length=255)],
    )


class PendingGlossaryTermScoreStore(Protocol):
    """Keeps pending glossary term scores by code."""

    def find(self, code: str) -> PendingGlossaryTermScore | None: ...

    def save(self, item: PendingGlossaryTermScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingGlossaryTermScore]: ...


@dataclass
class MemoryPendingGlossaryTermScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingGlossaryTermScore]
    order: list[str]

    def find(self, code: str) -> PendingGlossaryTermScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingGlossaryTermScore) -> None:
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

    def list(self) -> list[PendingGlossaryTermScore]:
        out: list[PendingGlossaryTermScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_glossary_term_score_store() -> PendingGlossaryTermScoreStore:
    return MemoryPendingGlossaryTermScoreStore(items={}, order=[])


@dataclass
class CachedPendingGlossaryTermScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingGlossaryTermScoreStore
    entries: dict[str, PendingGlossaryTermScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingGlossaryTermScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingGlossaryTermScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingGlossaryTermScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingGlossaryTermScore]:
        return self.inner.list()


def new_cached_pending_glossary_term_score_store(
    inner: MemoryPendingGlossaryTermScoreStore,
    ttl: int,
    clock: Clock,
) -> PendingGlossaryTermScoreStore:
    return CachedPendingGlossaryTermScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingGlossaryTermScoreQuery:
    """Selects pending glossary term scores. Empty fields match all."""

    channel: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingGlossaryTermScore) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingGlossaryTermScore]) -> list[PendingGlossaryTermScore]:
        matched: list[PendingGlossaryTermScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_glossary_term_scores(
    store: PendingGlossaryTermScoreStore,
    query: PendingGlossaryTermScoreQuery,
) -> list[PendingGlossaryTermScore]:
    return query.apply(store.list())


@dataclass
class PendingGlossaryTermScoreView:
    """How screens and exports show a pending glossary term score."""

    code_text: str
    title: str
    weight: str
    channel_text: str
    watermark: str
    freshness_hours_text: str
    segment: str
    retries: str
    status_label: str


def to_pending_glossary_term_score_view(item: PendingGlossaryTermScore) -> PendingGlossaryTermScoreView:
    return PendingGlossaryTermScoreView(
        code_text=item.code,
        title=item.title,
        weight=format(item.weight, ".2f"),
        channel_text=item.channel,
        watermark=str(item.watermark),
        freshness_hours_text=str(item.freshness_hours),
        segment=item.segment,
        retries=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_pending_glossary_term_score_views(
    items: list[PendingGlossaryTermScore],
) -> list[PendingGlossaryTermScoreView]:
    views: list[PendingGlossaryTermScoreView] = []
    for item in items:
        views.append(to_pending_glossary_term_score_view(item))
    return views


def sum_pending_glossary_term_score_view(view: PendingGlossaryTermScoreView) -> float:
    parsed_weight = float(view.weight)
    parsed_watermark = int(view.watermark)
    parsed_freshness_hours = int(view.freshness_hours_text)
    return parsed_weight + float(parsed_watermark) + float(parsed_freshness_hours)


@dataclass
class PendingGlossaryTermScoreReport:
    """Totals of pending glossary term scores by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_pending_glossary_term_score_report(
    title: str,
    items: list[PendingGlossaryTermScore],
    clock: Clock,
) -> PendingGlossaryTermScoreReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return PendingGlossaryTermScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PendingGlossaryTermScoreWorkflow:
    """Moves pending glossary term scores through their life cycle and keeps a journal of what it did."""

    store: PendingGlossaryTermScoreStore
    validator: PendingGlossaryTermScoreValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending glossary term score {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingGlossaryTermScoreStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending glossary term score {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingGlossaryTermScoreStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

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


def new_pending_glossary_term_score_workflow(
    store: PendingGlossaryTermScoreStore,
    clock: Clock,
) -> PendingGlossaryTermScoreWorkflow:
    return PendingGlossaryTermScoreWorkflow(
        store=store,
        validator=default_pending_glossary_term_score_validator(),
        clock=clock,
        journal=[],
    )


def pending_glossary_term_score_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.83
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def pending_glossary_term_score_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def classify_pending_glossary_term_score(score: float) -> str:
    """Names the band a pending glossary term score score falls in."""
    if score < 1.7:
        return "minimal"
    if score < 79.2:
        return "low"
    if score < 99.4:
        return "watch"
    return "high"
