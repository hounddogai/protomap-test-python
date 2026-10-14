"""Strict check run estimates: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StrictCheckRunEstimateStatus(StrEnum):
    """Where a strict check run estimate is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class StrictCheckRunEstimate:
    """The record of a strict check run estimate and its current status."""

    code: str
    title: str
    notes: str
    locale: str
    model_id: str
    reviewer: str
    amount: float
    status: StrictCheckRunEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictCheckRunEstimateStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: StrictCheckRunEstimateStatus) -> bool:
        match self.status:
            case StrictCheckRunEstimateStatus.OPEN:
                return next_ == StrictCheckRunEstimateStatus.IN_REVIEW or next_ == StrictCheckRunEstimateStatus.REOPENED
            case StrictCheckRunEstimateStatus.IN_REVIEW:
                match next_:
                    case StrictCheckRunEstimateStatus.RESOLVED | StrictCheckRunEstimateStatus.REOPENED:
                        return True
                return False
            case StrictCheckRunEstimateStatus.RESOLVED:
                match next_:
                    case StrictCheckRunEstimateStatus.REOPENED:
                        return True
                return False
            case StrictCheckRunEstimateStatus.REOPENED:
                return next_ == StrictCheckRunEstimateStatus.ARCHIVED
        return False

    def move_to(self, next_: StrictCheckRunEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict check run estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'strict check run estimate'} {self.code}"

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> StrictCheckRunEstimate:
        return StrictCheckRunEstimate(
            code=self.code,
            title=self.title,
            notes=self.notes,
            locale=self.locale,
            model_id=self.model_id,
            reviewer=self.reviewer,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_strict_check_run_estimate(code: str, title: str) -> StrictCheckRunEstimate:
    """Starts a strict check run estimate in status open."""
    return StrictCheckRunEstimate(
        code=code,
        title=title,
        notes="",
        locale="",
        model_id="",
        reviewer="",
        amount=0.0,
        status=StrictCheckRunEstimateStatus.OPEN,
    )


class StrictCheckRunEstimateRule(Protocol):
    """A rule a strict check run estimate must pass. Check returns its problems, or none."""

    def check(self, item: StrictCheckRunEstimate) -> list[str]: ...


@dataclass
class StrictCheckRunEstimateAmountRangeRule:
    min: float
    max: float

    def check(self, item: StrictCheckRunEstimate) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class StrictCheckRunEstimateTitleLengthRule:
    max_length: int

    def check(self, item: StrictCheckRunEstimate) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictCheckRunEstimateRequiredLocaleRule:
    message: str

    def check(self, item: StrictCheckRunEstimate) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictCheckRunEstimateLocaleLengthRule:
    max_length: int

    def check(self, item: StrictCheckRunEstimate) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictCheckRunEstimateValidator:
    """Runs every rule of a strict check run estimate."""

    rules: list[StrictCheckRunEstimateRule]

    def validate(self, item: StrictCheckRunEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictCheckRunEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictCheckRunEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_check_run_estimate_validator() -> StrictCheckRunEstimateValidator:
    return StrictCheckRunEstimateValidator(
        rules=[StrictCheckRunEstimateAmountRangeRule(min=5.3, max=770.1), StrictCheckRunEstimateTitleLengthRule(max_length=3600), StrictCheckRunEstimateRequiredLocaleRule(message="strict check run estimate needs an entry"), StrictCheckRunEstimateLocaleLengthRule(max_length=120)],
    )


class StrictCheckRunEstimateStore(Protocol):
    """Keeps strict check run estimates by code."""

    def find(self, code: str) -> StrictCheckRunEstimate | None: ...

    def save(self, item: StrictCheckRunEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictCheckRunEstimate]: ...


@dataclass
class MemoryStrictCheckRunEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictCheckRunEstimate]
    order: list[str]

    def find(self, code: str) -> StrictCheckRunEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictCheckRunEstimate) -> None:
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

    def list(self) -> list[StrictCheckRunEstimate]:
        out: list[StrictCheckRunEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_check_run_estimate_store() -> StrictCheckRunEstimateStore:
    return MemoryStrictCheckRunEstimateStore(items={}, order=[])


@dataclass
class CachedStrictCheckRunEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictCheckRunEstimateStore
    entries: dict[str, StrictCheckRunEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictCheckRunEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictCheckRunEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictCheckRunEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictCheckRunEstimate]:
        return self.inner.list()


def new_cached_strict_check_run_estimate_store(
    inner: MemoryStrictCheckRunEstimateStore,
    ttl: int,
    clock: Clock,
) -> StrictCheckRunEstimateStore:
    return CachedStrictCheckRunEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictCheckRunEstimateQuery:
    """Selects strict check run estimates. Empty fields match all."""

    locale: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictCheckRunEstimate) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictCheckRunEstimate]) -> list[StrictCheckRunEstimate]:
        matched: list[StrictCheckRunEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_check_run_estimates(
    store: StrictCheckRunEstimateStore,
    query: StrictCheckRunEstimateQuery,
) -> list[StrictCheckRunEstimate]:
    return query.apply(store.list())


@dataclass
class StrictCheckRunEstimateView:
    """How screens and exports show a strict check run estimate."""

    code_text: str
    title: str
    notes_text: str
    locale: str
    model_id: str
    reviewer: str
    amount: str
    status_label: str


def to_strict_check_run_estimate_view(item: StrictCheckRunEstimate) -> StrictCheckRunEstimateView:
    return StrictCheckRunEstimateView(
        code_text=item.code,
        title=truncate(item.title, 64),
        notes_text=truncate(item.notes, 120),
        locale=item.locale,
        model_id=item.model_id,
        reviewer=item.reviewer,
        amount=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_strict_check_run_estimate_views(items: list[StrictCheckRunEstimate]) -> list[StrictCheckRunEstimateView]:
    views: list[StrictCheckRunEstimateView] = []
    for item in items:
        views.append(to_strict_check_run_estimate_view(item))
    return views


def sum_strict_check_run_estimate_view(view: StrictCheckRunEstimateView) -> float:
    parsed_amount = float(view.amount)
    return parsed_amount


@dataclass
class StrictCheckRunEstimateReport:
    """Totals of strict check run estimates by locale."""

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


def build_strict_check_run_estimate_report(
    title: str,
    items: list[StrictCheckRunEstimate],
    clock: Clock,
) -> StrictCheckRunEstimateReport:
    groups: dict[str, list[StrictCheckRunEstimate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictCheckRunEstimate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return StrictCheckRunEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_strict_check_run_estimate_code(code: str) -> str:
    """Puts a strict check run estimate code in its canonical SCRE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SCRE-"):
        return clean
    return f"SCRE-{clean.replace(' ', '-')}"


def merge_strict_check_run_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
