"""Primary analysis forecasts: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryAnalysisForecastStatus(StrEnum):
    """Where a primary analysis forecast is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PrimaryAnalysisForecast:
    """A primary analysis forecast as the analysis team keeps it."""

    code: str
    title: str
    retries: int
    score: float
    watermark: int
    maximum: float
    cost: float
    status: PrimaryAnalysisForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryAnalysisForecastStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PrimaryAnalysisForecastStatus) -> bool:
        match self.status:
            case PrimaryAnalysisForecastStatus.NEW:
                return next_ == PrimaryAnalysisForecastStatus.RUNNING or next_ == PrimaryAnalysisForecastStatus.FAILED
            case PrimaryAnalysisForecastStatus.QUEUED:
                match next_:
                    case PrimaryAnalysisForecastStatus.DONE | PrimaryAnalysisForecastStatus.FAILED:
                        return True
                return False
            case PrimaryAnalysisForecastStatus.RUNNING:
                match next_:
                    case PrimaryAnalysisForecastStatus.DONE | PrimaryAnalysisForecastStatus.FAILED:
                        return True
                return False
            case PrimaryAnalysisForecastStatus.DONE:
                return next_ == PrimaryAnalysisForecastStatus.FAILED
        return False

    def move_to(self, next_: PrimaryAnalysisForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary analysis forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_value(self) -> float:
        return round(self.maximum - self.score, 2)

    def copy(self) -> PrimaryAnalysisForecast:
        return PrimaryAnalysisForecast(
            code=self.code,
            title=self.title,
            retries=self.retries,
            score=self.score,
            watermark=self.watermark,
            maximum=self.maximum,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_primary_analysis_forecast(code: str, title: str) -> PrimaryAnalysisForecast:
    """Starts a primary analysis forecast in status new."""
    return PrimaryAnalysisForecast(
        code=code,
        title=title,
        retries=0,
        score=0.0,
        watermark=0,
        maximum=0.0,
        cost=0.0,
        status=PrimaryAnalysisForecastStatus.NEW,
    )


class PrimaryAnalysisForecastRule(Protocol):
    """A rule a primary analysis forecast must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryAnalysisForecast) -> list[str]: ...


@dataclass
class PrimaryAnalysisForecastTitleLengthRule:
    max_length: int

    def check(self, item: PrimaryAnalysisForecast) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryAnalysisForecastScoreRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryAnalysisForecast) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryAnalysisForecastCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryAnalysisForecast) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryAnalysisForecastValidator:
    """Runs every rule of a primary analysis forecast."""

    rules: list[PrimaryAnalysisForecastRule]

    def validate(self, item: PrimaryAnalysisForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryAnalysisForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryAnalysisForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_analysis_forecast_validator() -> PrimaryAnalysisForecastValidator:
    return PrimaryAnalysisForecastValidator(
        rules=[PrimaryAnalysisForecastTitleLengthRule(max_length=16), PrimaryAnalysisForecastScoreRangeRule(min=0.7, max=1459.6), PrimaryAnalysisForecastCodePrefixRule(prefix="OPS")],
    )


class PrimaryAnalysisForecastStore(Protocol):
    """Keeps primary analysis forecasts by code."""

    def find(self, code: str) -> PrimaryAnalysisForecast | None: ...

    def save(self, item: PrimaryAnalysisForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryAnalysisForecast]: ...


@dataclass
class MemoryPrimaryAnalysisForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryAnalysisForecast]
    order: list[str]

    def find(self, code: str) -> PrimaryAnalysisForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryAnalysisForecast) -> None:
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

    def list(self) -> list[PrimaryAnalysisForecast]:
        out: list[PrimaryAnalysisForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_analysis_forecast_store() -> PrimaryAnalysisForecastStore:
    return MemoryPrimaryAnalysisForecastStore(items={}, order=[])


@dataclass
class CachedPrimaryAnalysisForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryAnalysisForecastStore
    entries: dict[str, PrimaryAnalysisForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryAnalysisForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryAnalysisForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryAnalysisForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryAnalysisForecast]:
        return self.inner.list()


def new_cached_primary_analysis_forecast_store(
    inner: MemoryPrimaryAnalysisForecastStore,
    ttl: int,
    clock: Clock,
) -> PrimaryAnalysisForecastStore:
    return CachedPrimaryAnalysisForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryAnalysisForecastQuery:
    """Selects primary analysis forecasts. Empty fields match all."""

    title: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryAnalysisForecast) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryAnalysisForecast]) -> list[PrimaryAnalysisForecast]:
        matched: list[PrimaryAnalysisForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_analysis_forecasts(
    store: PrimaryAnalysisForecastStore,
    query: PrimaryAnalysisForecastQuery,
) -> list[PrimaryAnalysisForecast]:
    return query.apply(store.list())


@dataclass
class PrimaryAnalysisForecastReport:
    """Totals of primary analysis forecasts by title."""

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


def build_primary_analysis_forecast_report(
    title: str,
    items: list[PrimaryAnalysisForecast],
    clock: Clock,
) -> PrimaryAnalysisForecastReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryAnalysisForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimaryAnalysisForecastService:
    """Moves primary analysis forecasts through their life cycle and keeps a journal of what it did."""

    store: PrimaryAnalysisForecastStore
    validator: PrimaryAnalysisForecastValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary analysis forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryAnalysisForecastStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary analysis forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryAnalysisForecastStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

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


def new_primary_analysis_forecast_service(
    store: PrimaryAnalysisForecastStore,
    clock: Clock,
) -> PrimaryAnalysisForecastService:
    return PrimaryAnalysisForecastService(
        store=store,
        validator=default_primary_analysis_forecast_validator(),
        clock=clock,
        journal=[],
    )


def normalize_primary_analysis_forecast_code(code: str) -> str:
    """Puts a primary analysis forecast code in its canonical PAF- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PAF-"):
        return clean
    return f"PAF-{clean.replace(' ', '-')}"


def primary_analysis_forecast_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.83
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
