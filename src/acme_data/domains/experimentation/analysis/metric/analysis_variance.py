"""Analysis variances: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.exposure.score.exposure_exception import normalize_exposure_exception_code
from acme_data.domains.experimentation.exposure.score.exposure_score import ExposureScore
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AnalysisVarianceStatus(StrEnum):
    """Where a analysis variance is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class AnalysisVariance:
    """One analysis variance, with what the planners need to act on it."""

    code: str
    name: str
    pinned: bool
    minimum: float
    currency: str
    amount: float
    ceiling: float
    status: AnalysisVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AnalysisVarianceStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: AnalysisVarianceStatus) -> bool:
        match self.status:
            case AnalysisVarianceStatus.DRAFT:
                return next_ == AnalysisVarianceStatus.ACTIVE
            case AnalysisVarianceStatus.PENDING:
                match next_:
                    case AnalysisVarianceStatus.SUSPENDED | AnalysisVarianceStatus.CLOSED:
                        return True
                return False
            case AnalysisVarianceStatus.ACTIVE:
                return next_ == AnalysisVarianceStatus.CLOSED
            case AnalysisVarianceStatus.SUSPENDED:
                match next_:
                    case AnalysisVarianceStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: AnalysisVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"analysis variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'analysis variance'} {self.code}"

    def effective_load(self) -> float:
        return round(self.ceiling + self.amount, 2)

    def copy(self) -> AnalysisVariance:
        return AnalysisVariance(
            code=self.code,
            name=self.name,
            pinned=self.pinned,
            minimum=self.minimum,
            currency=self.currency,
            amount=self.amount,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_analysis_variance(code: str, name: str) -> AnalysisVariance:
    """Starts a analysis variance in status draft."""
    return AnalysisVariance(
        code=code,
        name=name,
        pinned=False,
        minimum=0.0,
        currency="",
        amount=0.0,
        ceiling=0.0,
        status=AnalysisVarianceStatus.DRAFT,
    )


class AnalysisVarianceRule(Protocol):
    """A rule a analysis variance must pass. Check returns its problems, or none."""

    def check(self, item: AnalysisVariance) -> list[str]: ...


@dataclass
class AnalysisVarianceCeilingRangeRule:
    min: float
    max: float

    def check(self, item: AnalysisVariance) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class AnalysisVarianceAmountRangeRule:
    min: float
    max: float

    def check(self, item: AnalysisVariance) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AnalysisVarianceRequiredCodeRule:
    message: str

    def check(self, item: AnalysisVariance) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AnalysisVarianceMinimumRangeRule:
    min: float
    max: float

    def check(self, item: AnalysisVariance) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class AnalysisVarianceRequiredNameRule:
    message: str

    def check(self, item: AnalysisVariance) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class AnalysisVarianceRequiredCurrencyRule:
    message: str

    def check(self, item: AnalysisVariance) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class AnalysisVarianceValidator:
    """Runs every rule of a analysis variance."""

    rules: list[AnalysisVarianceRule]

    def validate(self, item: AnalysisVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AnalysisVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AnalysisVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_analysis_variance_validator() -> AnalysisVarianceValidator:
    return AnalysisVarianceValidator(
        rules=[AnalysisVarianceCeilingRangeRule(min=3.5, max=3300.1), AnalysisVarianceAmountRangeRule(min=0.1, max=160.0), AnalysisVarianceRequiredCodeRule(message="analysis variance needs an entry"), AnalysisVarianceMinimumRangeRule(min=5.0, max=3842.1), AnalysisVarianceRequiredNameRule(message="analysis variance needs an entry"), AnalysisVarianceRequiredCurrencyRule(message="analysis variance needs this field")],
    )


class AnalysisVarianceStore(Protocol):
    """Keeps analysis variances by code."""

    def find(self, code: str) -> AnalysisVariance | None: ...

    def save(self, item: AnalysisVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AnalysisVariance]: ...


@dataclass
class MemoryAnalysisVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AnalysisVariance]
    order: list[str]

    def find(self, code: str) -> AnalysisVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AnalysisVariance) -> None:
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

    def list(self) -> list[AnalysisVariance]:
        out: list[AnalysisVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_analysis_variance_store() -> AnalysisVarianceStore:
    return MemoryAnalysisVarianceStore(items={}, order=[])


@dataclass
class CachedAnalysisVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAnalysisVarianceStore
    entries: dict[str, AnalysisVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AnalysisVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AnalysisVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AnalysisVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AnalysisVariance]:
        return self.inner.list()


def new_cached_analysis_variance_store(
    inner: MemoryAnalysisVarianceStore,
    ttl: int,
    clock: Clock,
) -> AnalysisVarianceStore:
    return CachedAnalysisVarianceStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AnalysisVarianceQuery:
    """Selects analysis variances. Empty fields match all."""

    name: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: AnalysisVariance) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AnalysisVariance]) -> list[AnalysisVariance]:
        matched: list[AnalysisVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_analysis_variances(store: AnalysisVarianceStore, query: AnalysisVarianceQuery) -> list[AnalysisVariance]:
    return query.apply(store.list())


@dataclass
class AnalysisVarianceView:
    """How screens and exports show a analysis variance."""

    code: str
    name: str
    pinned: str
    minimum_text: str
    currency: str
    amount_text: str
    ceiling: str
    status_label: str


def to_analysis_variance_view(item: AnalysisVariance) -> AnalysisVarianceView:
    return AnalysisVarianceView(
        code=truncate(item.code, 120),
        name=truncate(item.name, 40),
        pinned=f"{item.pinned}",
        minimum_text=format(item.minimum, ".2f"),
        currency=item.currency,
        amount_text=format(item.amount, ".2f"),
        ceiling=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_analysis_variance_views(items: list[AnalysisVariance]) -> list[AnalysisVarianceView]:
    views: list[AnalysisVarianceView] = []
    for item in items:
        views.append(to_analysis_variance_view(item))
    return views


def sum_analysis_variance_view(view: AnalysisVarianceView) -> float:
    parsed_minimum = float(view.minimum_text)
    parsed_amount = float(view.amount_text)
    parsed_ceiling = float(view.ceiling)
    return parsed_minimum + parsed_amount + parsed_ceiling


@dataclass
class AnalysisVarianceReport:
    """Totals of analysis variances by name."""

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


def build_analysis_variance_report(
    title: str,
    items: list[AnalysisVariance],
    clock: Clock,
) -> AnalysisVarianceReport:
    groups: dict[str, list[AnalysisVariance]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AnalysisVariance] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return AnalysisVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AnalysisVarianceWorkflow:
    """Moves analysis variances through their life cycle and keeps a journal of what it did."""

    store: AnalysisVarianceStore
    validator: AnalysisVarianceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(AnalysisVarianceStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AnalysisVarianceStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_analysis_variance_workflow(store: AnalysisVarianceStore, clock: Clock) -> AnalysisVarianceWorkflow:
    return AnalysisVarianceWorkflow(
        store=store,
        validator=default_analysis_variance_validator(),
        clock=clock,
        journal=[],
    )


def analysis_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def analysis_variance_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 96360.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 96360.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_exposure_scores_for_variance(items: list[ExposureScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_analysis_variances_from_score(items: list[ExposureScore]) -> list[AnalysisVariance]:
    out: list[AnalysisVariance] = []
    for item in items:
        derived = new_analysis_variance(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def summarize_analysis_variance(item: AnalysisVariance) -> str:
    return normalize_exposure_exception_code(item.code)
