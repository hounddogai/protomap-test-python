"""Pending analysis scores: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PendingAnalysisScoreStatus(StrEnum):
    """Where a pending analysis score is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PendingAnalysisScore:
    """A pending analysis score. Its code is unique within a tenant."""

    code: str
    name: str
    rate: float
    batch_size: int
    quantity: int
    freshness_hours: int
    ceiling: float
    version: int
    status: PendingAnalysisScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingAnalysisScoreStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PendingAnalysisScoreStatus) -> bool:
        match self.status:
            case PendingAnalysisScoreStatus.NEW:
                return next_ == PendingAnalysisScoreStatus.RUNNING or next_ == PendingAnalysisScoreStatus.FAILED
            case PendingAnalysisScoreStatus.QUEUED:
                return next_ == PendingAnalysisScoreStatus.RUNNING
            case PendingAnalysisScoreStatus.RUNNING:
                match next_:
                    case PendingAnalysisScoreStatus.DONE | PendingAnalysisScoreStatus.FAILED:
                        return True
                return False
            case PendingAnalysisScoreStatus.DONE:
                match next_:
                    case PendingAnalysisScoreStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingAnalysisScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending analysis score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'pending analysis score'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(float(self.version) * float(self.batch_size), 2)

    def copy(self) -> PendingAnalysisScore:
        return PendingAnalysisScore(
            code=self.code,
            name=self.name,
            rate=self.rate,
            batch_size=self.batch_size,
            quantity=self.quantity,
            freshness_hours=self.freshness_hours,
            ceiling=self.ceiling,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_pending_analysis_score(code: str, name: str) -> PendingAnalysisScore:
    """Starts a pending analysis score in status new."""
    return PendingAnalysisScore(
        code=code,
        name=name,
        rate=0.0,
        batch_size=0,
        quantity=0,
        freshness_hours=0,
        ceiling=0.0,
        version=0,
        status=PendingAnalysisScoreStatus.NEW,
    )


class PendingAnalysisScoreRule(Protocol):
    """A rule a pending analysis score must pass. Check returns its problems, or none."""

    def check(self, item: PendingAnalysisScore) -> list[str]: ...


@dataclass
class PendingAnalysisScoreRequiredNameRule:
    message: str

    def check(self, item: PendingAnalysisScore) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingAnalysisScoreCodeLengthRule:
    max_length: int

    def check(self, item: PendingAnalysisScore) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingAnalysisScoreAllowedCodeRule:
    allowed: list[str]

    def check(self, item: PendingAnalysisScore) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is expired"]
        return []


@dataclass
class PendingAnalysisScoreRateRangeRule:
    min: float
    max: float

    def check(self, item: PendingAnalysisScore) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class PendingAnalysisScoreValidator:
    """Runs every rule of a pending analysis score."""

    rules: list[PendingAnalysisScoreRule]

    def validate(self, item: PendingAnalysisScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingAnalysisScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingAnalysisScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_analysis_score_validator() -> PendingAnalysisScoreValidator:
    return PendingAnalysisScoreValidator(
        rules=[PendingAnalysisScoreRequiredNameRule(message="pending analysis score needs this field"), PendingAnalysisScoreCodeLengthRule(max_length=64), PendingAnalysisScoreAllowedCodeRule(allowed=["regional"]), PendingAnalysisScoreRateRangeRule(min=0.9, max=1731.7)],
    )


class PendingAnalysisScoreStore(Protocol):
    """Keeps pending analysis scores by code."""

    def find(self, code: str) -> PendingAnalysisScore | None: ...

    def save(self, item: PendingAnalysisScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingAnalysisScore]: ...


@dataclass
class MemoryPendingAnalysisScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingAnalysisScore]
    order: list[str]

    def find(self, code: str) -> PendingAnalysisScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingAnalysisScore) -> None:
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

    def list(self) -> list[PendingAnalysisScore]:
        out: list[PendingAnalysisScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_analysis_score_store() -> PendingAnalysisScoreStore:
    return MemoryPendingAnalysisScoreStore(items={}, order=[])


@dataclass
class CachedPendingAnalysisScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingAnalysisScoreStore
    entries: dict[str, PendingAnalysisScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingAnalysisScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingAnalysisScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingAnalysisScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingAnalysisScore]:
        return self.inner.list()


def new_cached_pending_analysis_score_store(
    inner: MemoryPendingAnalysisScoreStore,
    ttl: int,
    clock: Clock,
) -> PendingAnalysisScoreStore:
    return CachedPendingAnalysisScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingAnalysisScoreQuery:
    """Selects pending analysis scores. Empty fields match all."""

    name: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingAnalysisScore) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingAnalysisScore]) -> list[PendingAnalysisScore]:
        matched: list[PendingAnalysisScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_analysis_scores(
    store: PendingAnalysisScoreStore,
    query: PendingAnalysisScoreQuery,
) -> list[PendingAnalysisScore]:
    return query.apply(store.list())


@dataclass
class PendingAnalysisScoreView:
    """How screens and exports show a pending analysis score."""

    code_text: str
    name: str
    rate: str
    batch_size: str
    quantity: str
    freshness_hours: str
    ceiling: str
    version: str
    status_label: str


def to_pending_analysis_score_view(item: PendingAnalysisScore) -> PendingAnalysisScoreView:
    return PendingAnalysisScoreView(
        code_text=item.code,
        name=truncate(item.name, 64),
        rate=format(item.rate, ".2f"),
        batch_size=str(item.batch_size),
        quantity=str(item.quantity),
        freshness_hours=str(item.freshness_hours),
        ceiling=format(item.ceiling, ".2f"),
        version=str(item.version),
        status_label=f"{item.status}".upper(),
    )


def to_pending_analysis_score_views(items: list[PendingAnalysisScore]) -> list[PendingAnalysisScoreView]:
    views: list[PendingAnalysisScoreView] = []
    for item in items:
        views.append(to_pending_analysis_score_view(item))
    return views


def sum_pending_analysis_score_view(view: PendingAnalysisScoreView) -> float:
    parsed_rate = float(view.rate)
    parsed_batch_size = int(view.batch_size)
    parsed_quantity = int(view.quantity)
    return parsed_rate + float(parsed_batch_size) + float(parsed_quantity)


@dataclass
class PendingAnalysisScoreReport:
    """Totals of pending analysis scores by name."""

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


def build_pending_analysis_score_report(
    title: str,
    items: list[PendingAnalysisScore],
    clock: Clock,
) -> PendingAnalysisScoreReport:
    groups: dict[str, list[PendingAnalysisScore]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PendingAnalysisScore] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_exposure()), 2)
        counts[key] = len(members)
    return PendingAnalysisScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PendingAnalysisScoreCoordinator:
    """Moves pending analysis scores through their life cycle and keeps a journal of what it did."""

    store: PendingAnalysisScoreStore
    validator: PendingAnalysisScoreValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending analysis score {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingAnalysisScoreStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending analysis score {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingAnalysisScoreStatus.FAILED)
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


def new_pending_analysis_score_coordinator(
    store: PendingAnalysisScoreStore,
    clock: Clock,
) -> PendingAnalysisScoreCoordinator:
    return PendingAnalysisScoreCoordinator(
        store=store,
        validator=default_pending_analysis_score_validator(),
        clock=clock,
        journal=[],
    )


def probe_pending_analysis_score() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-analysis-score")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def pending_analysis_score_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def pending_analysis_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 93679.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 93679.0:
            break
        spent += amount
        accepted += 1
    return accepted
