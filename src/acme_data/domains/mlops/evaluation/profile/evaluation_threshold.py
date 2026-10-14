"""Evaluation thresholds: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class EvaluationThresholdStatus(StrEnum):
    """Where a evaluation threshold is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class EvaluationThreshold:
    """The record of a evaluation threshold and its current status."""

    code: str
    title: str
    locale: str
    score: float
    owner_team: str
    region: str
    status: EvaluationThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case EvaluationThresholdStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: EvaluationThresholdStatus) -> bool:
        match self.status:
            case EvaluationThresholdStatus.OPEN:
                return next_ == EvaluationThresholdStatus.REOPENED
            case EvaluationThresholdStatus.IN_REVIEW:
                match next_:
                    case EvaluationThresholdStatus.RESOLVED | EvaluationThresholdStatus.ARCHIVED:
                        return True
                return False
            case EvaluationThresholdStatus.RESOLVED:
                return next_ == EvaluationThresholdStatus.REOPENED or next_ == EvaluationThresholdStatus.ARCHIVED
            case EvaluationThresholdStatus.REOPENED:
                return next_ == EvaluationThresholdStatus.ARCHIVED
        return False

    def move_to(self, next_: EvaluationThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"evaluation threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'evaluation threshold'} {self.code}"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> EvaluationThreshold:
        return EvaluationThreshold(
            code=self.code,
            title=self.title,
            locale=self.locale,
            score=self.score,
            owner_team=self.owner_team,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_evaluation_threshold(code: str, title: str) -> EvaluationThreshold:
    """Starts a evaluation threshold in status open."""
    return EvaluationThreshold(
        code=code,
        title=title,
        locale="",
        score=0.0,
        owner_team="",
        region="",
        status=EvaluationThresholdStatus.OPEN,
    )


class EvaluationThresholdRule(Protocol):
    """A rule a evaluation threshold must pass. Check returns its problems, or none."""

    def check(self, item: EvaluationThreshold) -> list[str]: ...


@dataclass
class EvaluationThresholdRequiredOwnerTeamRule:
    message: str

    def check(self, item: EvaluationThreshold) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class EvaluationThresholdRequiredTitleRule:
    message: str

    def check(self, item: EvaluationThreshold) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class EvaluationThresholdTitleLengthRule:
    max_length: int

    def check(self, item: EvaluationThreshold) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class EvaluationThresholdValidator:
    """Runs every rule of a evaluation threshold."""

    rules: list[EvaluationThresholdRule]

    def validate(self, item: EvaluationThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: EvaluationThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[EvaluationThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_evaluation_threshold_validator() -> EvaluationThresholdValidator:
    return EvaluationThresholdValidator(
        rules=[EvaluationThresholdRequiredOwnerTeamRule(message="evaluation threshold needs this field"), EvaluationThresholdRequiredTitleRule(message="evaluation threshold needs a value"), EvaluationThresholdTitleLengthRule(max_length=1000)],
    )


class EvaluationThresholdStore(Protocol):
    """Keeps evaluation thresholds by code."""

    def find(self, code: str) -> EvaluationThreshold | None: ...

    def save(self, item: EvaluationThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[EvaluationThreshold]: ...


@dataclass
class MemoryEvaluationThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, EvaluationThreshold]
    order: list[str]

    def find(self, code: str) -> EvaluationThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: EvaluationThreshold) -> None:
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

    def list(self) -> list[EvaluationThreshold]:
        out: list[EvaluationThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_evaluation_threshold_store() -> EvaluationThresholdStore:
    return MemoryEvaluationThresholdStore(items={}, order=[])


@dataclass
class CachedEvaluationThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryEvaluationThresholdStore
    entries: dict[str, EvaluationThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> EvaluationThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> EvaluationThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: EvaluationThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[EvaluationThreshold]:
        return self.inner.list()


def new_cached_evaluation_threshold_store(
    inner: MemoryEvaluationThresholdStore,
    ttl: int,
    clock: Clock,
) -> EvaluationThresholdStore:
    return CachedEvaluationThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class EvaluationThresholdQuery:
    """Selects evaluation thresholds. Empty fields match all."""

    locale: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: EvaluationThreshold) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[EvaluationThreshold]) -> list[EvaluationThreshold]:
        matched: list[EvaluationThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_evaluation_thresholds(
    store: EvaluationThresholdStore,
    query: EvaluationThresholdQuery,
) -> list[EvaluationThreshold]:
    return query.apply(store.list())


@dataclass
class EvaluationThresholdView:
    """How screens and exports show a evaluation threshold."""

    code: str
    title: str
    locale: str
    score: str
    owner_team: str
    region_text: str
    status_label: str


def to_evaluation_threshold_view(item: EvaluationThreshold) -> EvaluationThresholdView:
    return EvaluationThresholdView(
        code=item.code,
        title=item.title,
        locale=item.locale,
        score=format(item.score, ".2f"),
        owner_team=item.owner_team,
        region_text=item.region,
        status_label=f"{item.status}".upper(),
    )


def to_evaluation_threshold_views(items: list[EvaluationThreshold]) -> list[EvaluationThresholdView]:
    views: list[EvaluationThresholdView] = []
    for item in items:
        views.append(to_evaluation_threshold_view(item))
    return views


def sum_evaluation_threshold_view(view: EvaluationThresholdView) -> float:
    parsed_score = float(view.score)
    return parsed_score


@dataclass
class EvaluationThresholdReport:
    """Totals of evaluation thresholds by locale."""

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


def build_evaluation_threshold_report(
    title: str,
    items: list[EvaluationThreshold],
    clock: Clock,
) -> EvaluationThresholdReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return EvaluationThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class EvaluationThresholdWorkflow:
    """Moves evaluation thresholds through their life cycle and keeps a journal of what it did."""

    store: EvaluationThresholdStore
    validator: EvaluationThresholdValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"evaluation threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(EvaluationThresholdStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"evaluation threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(EvaluationThresholdStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_evaluation_threshold_workflow(store: EvaluationThresholdStore, clock: Clock) -> EvaluationThresholdWorkflow:
    return EvaluationThresholdWorkflow(
        store=store,
        validator=default_evaluation_threshold_validator(),
        clock=clock,
        journal=[],
    )


def evaluation_threshold_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def merge_evaluation_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def evaluation_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.61
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_evaluation_threshold_code(code: str) -> str:
    """Puts a evaluation threshold code in its canonical ET- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ET-"):
        return clean
    return f"ET-{clean.replace(' ', '-')}"
