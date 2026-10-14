"""Deployment scores: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DeploymentScoreStatus(StrEnum):
    """Where a deployment score is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DeploymentScore:
    """The record of a deployment score and its current status."""

    code: str
    title: str
    reviewer: str
    external_ref: str
    ceiling: float
    threshold: float
    starts_at: int
    window_days: int
    status: DeploymentScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeploymentScoreStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DeploymentScoreStatus) -> bool:
        match self.status:
            case DeploymentScoreStatus.PLANNED:
                return next_ == DeploymentScoreStatus.SCHEDULED or next_ == DeploymentScoreStatus.CANCELLED
            case DeploymentScoreStatus.SCHEDULED:
                match next_:
                    case DeploymentScoreStatus.IN_PROGRESS | DeploymentScoreStatus.COMPLETED:
                        return True
                return False
            case DeploymentScoreStatus.IN_PROGRESS:
                return next_ == DeploymentScoreStatus.COMPLETED or next_ == DeploymentScoreStatus.CANCELLED
            case DeploymentScoreStatus.COMPLETED:
                match next_:
                    case DeploymentScoreStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: DeploymentScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"deployment score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'deployment score'} {self.code}"

    def net_total(self) -> float:
        return round(float(self.window_days) - self.ceiling, 2)

    def copy(self) -> DeploymentScore:
        return DeploymentScore(
            code=self.code,
            title=self.title,
            reviewer=self.reviewer,
            external_ref=self.external_ref,
            ceiling=self.ceiling,
            threshold=self.threshold,
            starts_at=self.starts_at,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_deployment_score(code: str, title: str) -> DeploymentScore:
    """Starts a deployment score in status planned."""
    return DeploymentScore(
        code=code,
        title=title,
        reviewer="",
        external_ref="",
        ceiling=0.0,
        threshold=0.0,
        starts_at=0,
        window_days=0,
        status=DeploymentScoreStatus.PLANNED,
    )


class DeploymentScoreRule(Protocol):
    """A rule a deployment score must pass. Check returns its problems, or none."""

    def check(self, item: DeploymentScore) -> list[str]: ...


@dataclass
class DeploymentScoreRequiredReviewerRule:
    message: str

    def check(self, item: DeploymentScore) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class DeploymentScoreExternalRefLengthRule:
    max_length: int

    def check(self, item: DeploymentScore) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeploymentScoreCodePrefixRule:
    prefix: str

    def check(self, item: DeploymentScore) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DeploymentScoreRequiredTitleRule:
    message: str

    def check(self, item: DeploymentScore) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class DeploymentScoreStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: DeploymentScore) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DeploymentScoreReviewerLengthRule:
    max_length: int

    def check(self, item: DeploymentScore) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeploymentScoreValidator:
    """Runs every rule of a deployment score."""

    rules: list[DeploymentScoreRule]

    def validate(self, item: DeploymentScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DeploymentScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeploymentScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_deployment_score_validator() -> DeploymentScoreValidator:
    return DeploymentScoreValidator(
        rules=[DeploymentScoreRequiredReviewerRule(message="deployment score needs an entry"), DeploymentScoreExternalRefLengthRule(max_length=1000), DeploymentScoreCodePrefixRule(prefix="REF"), DeploymentScoreRequiredTitleRule(message="deployment score needs an entry"), DeploymentScoreStartsAtRangeRule(min=1000, max=86400), DeploymentScoreReviewerLengthRule(max_length=86400)],
    )


class DeploymentScoreStore(Protocol):
    """Keeps deployment scores by code."""

    def find(self, code: str) -> DeploymentScore | None: ...

    def save(self, item: DeploymentScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeploymentScore]: ...


@dataclass
class MemoryDeploymentScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeploymentScore]
    order: list[str]

    def find(self, code: str) -> DeploymentScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeploymentScore) -> None:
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

    def list(self) -> list[DeploymentScore]:
        out: list[DeploymentScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_deployment_score_store() -> DeploymentScoreStore:
    return MemoryDeploymentScoreStore(items={}, order=[])


@dataclass
class CachedDeploymentScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeploymentScoreStore
    entries: dict[str, DeploymentScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeploymentScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeploymentScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeploymentScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeploymentScore]:
        return self.inner.list()


def new_cached_deployment_score_store(
    inner: MemoryDeploymentScoreStore,
    ttl: int,
    clock: Clock,
) -> DeploymentScoreStore:
    return CachedDeploymentScoreStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DeploymentScoreQuery:
    """Selects deployment scores. Empty fields match all."""

    title: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: DeploymentScore) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeploymentScore]) -> list[DeploymentScore]:
        matched: list[DeploymentScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_deployment_scores(store: DeploymentScoreStore, query: DeploymentScoreQuery) -> list[DeploymentScore]:
    return query.apply(store.list())


@dataclass
class DeploymentScoreView:
    """How screens and exports show a deployment score."""

    code_text: str
    title: str
    reviewer: str
    external_ref: str
    ceiling: str
    threshold: str
    starts_at: str
    window_days_text: str
    status_label: str


def to_deployment_score_view(item: DeploymentScore) -> DeploymentScoreView:
    return DeploymentScoreView(
        code_text=item.code,
        title=item.title,
        reviewer=item.reviewer,
        external_ref=item.external_ref,
        ceiling=format(item.ceiling, ".2f"),
        threshold=format(item.threshold, ".2f"),
        starts_at=str(item.starts_at),
        window_days_text=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_deployment_score_views(items: list[DeploymentScore]) -> list[DeploymentScoreView]:
    views: list[DeploymentScoreView] = []
    for item in items:
        views.append(to_deployment_score_view(item))
    return views


def sum_deployment_score_view(view: DeploymentScoreView) -> float:
    parsed_ceiling = float(view.ceiling)
    parsed_threshold = float(view.threshold)
    parsed_starts_at = int(view.starts_at)
    return parsed_ceiling + parsed_threshold + float(parsed_starts_at)


@dataclass
class DeploymentScoreReport:
    """Totals of deployment scores by title."""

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


def build_deployment_score_report(title: str, items: list[DeploymentScore], clock: Clock) -> DeploymentScoreReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return DeploymentScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DeploymentScoreService:
    """Moves deployment scores through their life cycle and keeps a journal of what it did."""

    store: DeploymentScoreStore
    validator: DeploymentScoreValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment score {code} not found")
        self.validator.require_valid(item)
        item.move_to(DeploymentScoreStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment score {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DeploymentScoreStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_deployment_score_service(store: DeploymentScoreStore, clock: Clock) -> DeploymentScoreService:
    return DeploymentScoreService(
        store=store,
        validator=default_deployment_score_validator(),
        clock=clock,
        journal=[],
    )


def probe_deployment_score() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("deployment-score")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def deployment_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 15885.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 15885.0:
            break
        spent += amount
        accepted += 1
    return accepted


def deployment_score_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def merge_deployment_score_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
