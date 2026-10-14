"""Capped parameter scores: the record, its validation rules, stores, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.parameter.parameter_entry.scheduled_parameter_review import (
    ScheduledParameterReview,
)
from acme_data.domains.notebooks.parameter.parameter_entry.weighted_parameter_entry import (
    classify_weighted_parameter_entry,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedParameterScoreStatus(StrEnum):
    """Where a capped parameter score is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CappedParameterScore:
    """A capped parameter score. Its code is unique within a tenant."""

    code: str
    label: str
    row_count: int
    locale: str
    revision: int
    window_days: int
    job_id: str
    column: str
    status: CappedParameterScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedParameterScoreStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CappedParameterScoreStatus) -> bool:
        match self.status:
            case CappedParameterScoreStatus.IDLE:
                return next_ == CappedParameterScoreStatus.READY
            case CappedParameterScoreStatus.WARMING:
                match next_:
                    case CappedParameterScoreStatus.READY | CappedParameterScoreStatus.DRAINING:
                        return True
                return False
            case CappedParameterScoreStatus.READY:
                return next_ == CappedParameterScoreStatus.DRAINING
            case CappedParameterScoreStatus.DRAINING:
                match next_:
                    case CappedParameterScoreStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedParameterScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped parameter score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def effective_value(self) -> float:
        return round(float(self.revision) + float(self.row_count), 2)

    def copy(self) -> CappedParameterScore:
        return CappedParameterScore(
            code=self.code,
            label=self.label,
            row_count=self.row_count,
            locale=self.locale,
            revision=self.revision,
            window_days=self.window_days,
            job_id=self.job_id,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_capped_parameter_score(code: str, label: str) -> CappedParameterScore:
    """Starts a capped parameter score in status idle."""
    return CappedParameterScore(
        code=code,
        label=label,
        row_count=0,
        locale="",
        revision=0,
        window_days=0,
        job_id="",
        column="",
        status=CappedParameterScoreStatus.IDLE,
    )


class CappedParameterScoreRule(Protocol):
    """A rule a capped parameter score must pass. Check returns its problems, or none."""

    def check(self, item: CappedParameterScore) -> list[str]: ...


@dataclass
class CappedParameterScoreRequiredLabelRule:
    message: str

    def check(self, item: CappedParameterScore) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedParameterScoreLabelLengthRule:
    max_length: int

    def check(self, item: CappedParameterScore) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedParameterScoreCodePrefixRule:
    prefix: str

    def check(self, item: CappedParameterScore) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedParameterScoreValidator:
    """Runs every rule of a capped parameter score."""

    rules: list[CappedParameterScoreRule]

    def validate(self, item: CappedParameterScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedParameterScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedParameterScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_parameter_score_validator() -> CappedParameterScoreValidator:
    return CappedParameterScoreValidator(
        rules=[CappedParameterScoreRequiredLabelRule(message="capped parameter score needs this field"), CappedParameterScoreLabelLengthRule(max_length=64), CappedParameterScoreCodePrefixRule(prefix="Q")],
    )


class CappedParameterScoreStore(Protocol):
    """Keeps capped parameter scores by code."""

    def find(self, code: str) -> CappedParameterScore | None: ...

    def save(self, item: CappedParameterScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedParameterScore]: ...


@dataclass
class MemoryCappedParameterScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedParameterScore]
    order: list[str]

    def find(self, code: str) -> CappedParameterScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedParameterScore) -> None:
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

    def list(self) -> list[CappedParameterScore]:
        out: list[CappedParameterScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_parameter_score_store() -> CappedParameterScoreStore:
    return MemoryCappedParameterScoreStore(items={}, order=[])


@dataclass
class CachedCappedParameterScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedParameterScoreStore
    entries: dict[str, CappedParameterScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedParameterScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedParameterScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedParameterScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedParameterScore]:
        return self.inner.list()


def new_cached_capped_parameter_score_store(
    inner: MemoryCappedParameterScoreStore,
    ttl: int,
    clock: Clock,
) -> CappedParameterScoreStore:
    return CachedCappedParameterScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedParameterScoreQuery:
    """Selects capped parameter scores. Empty fields match all."""

    locale: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedParameterScore) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedParameterScore]) -> list[CappedParameterScore]:
        matched: list[CappedParameterScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_parameter_scores(
    store: CappedParameterScoreStore,
    query: CappedParameterScoreQuery,
) -> list[CappedParameterScore]:
    return query.apply(store.list())


@dataclass
class CappedParameterScoreView:
    """How screens and exports show a capped parameter score."""

    code: str
    label_text: str
    row_count_text: str
    locale: str
    revision: str
    window_days_text: str
    job_id: str
    column_text: str
    status_label: str


def to_capped_parameter_score_view(item: CappedParameterScore) -> CappedParameterScoreView:
    return CappedParameterScoreView(
        code=item.code,
        label_text=item.label,
        row_count_text=str(item.row_count),
        locale=item.locale,
        revision=str(item.revision),
        window_days_text=str(item.window_days),
        job_id=item.job_id,
        column_text=item.column,
        status_label=f"{item.status}".upper(),
    )


def to_capped_parameter_score_views(items: list[CappedParameterScore]) -> list[CappedParameterScoreView]:
    views: list[CappedParameterScoreView] = []
    for item in items:
        views.append(to_capped_parameter_score_view(item))
    return views


def sum_capped_parameter_score_view(view: CappedParameterScoreView) -> float:
    parsed_row_count = int(view.row_count_text)
    parsed_revision = int(view.revision)
    parsed_window_days = int(view.window_days_text)
    return float(parsed_row_count) + float(parsed_revision) + float(parsed_window_days)


@dataclass
class CappedParameterScoreReport:
    """Totals of capped parameter scores by locale."""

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


def build_capped_parameter_score_report(
    title: str,
    items: list[CappedParameterScore],
    clock: Clock,
) -> CappedParameterScoreReport:
    groups: dict[str, list[CappedParameterScore]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CappedParameterScore] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_value()), 2)
        counts[key] = len(members)
    return CappedParameterScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def capped_parameter_score_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def capped_parameter_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 31432.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 31432.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_scheduled_parameter_reviews_for_score(items: list[ScheduledParameterReview]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_capped_parameter_scores_from_review(items: list[ScheduledParameterReview]) -> list[CappedParameterScore]:
    out: list[CappedParameterScore] = []
    for item in items:
        derived = new_capped_parameter_score(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def classify_capped_parameter_score(item: CappedParameterScore) -> str:
    return classify_weighted_parameter_entry(item.effective_value())
