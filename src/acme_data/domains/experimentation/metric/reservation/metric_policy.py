"""Metric policies: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class MetricPolicyStatus(StrEnum):
    """Where a metric policy is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class MetricPolicy:
    """A metric policy. Its code is unique within a tenant."""

    code: str
    title: str
    archived: bool
    budget: float
    checksum: str
    label: str
    expires_at: int
    window_days: int
    job_id: str
    status: MetricPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MetricPolicyStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: MetricPolicyStatus) -> bool:
        match self.status:
            case MetricPolicyStatus.IDLE:
                return next_ == MetricPolicyStatus.READY or next_ == MetricPolicyStatus.STOPPED
            case MetricPolicyStatus.WARMING:
                match next_:
                    case MetricPolicyStatus.READY | MetricPolicyStatus.STOPPED:
                        return True
                return False
            case MetricPolicyStatus.READY:
                match next_:
                    case MetricPolicyStatus.DRAINING | MetricPolicyStatus.STOPPED:
                        return True
                return False
            case MetricPolicyStatus.DRAINING:
                return next_ == MetricPolicyStatus.STOPPED
        return False

    def move_to(self, next_: MetricPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"metric policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.title}"

    def projected_exposure(self) -> float:
        return round(float(self.window_days) - float(self.expires_at), 2)

    def copy(self) -> MetricPolicy:
        return MetricPolicy(
            code=self.code,
            title=self.title,
            archived=self.archived,
            budget=self.budget,
            checksum=self.checksum,
            label=self.label,
            expires_at=self.expires_at,
            window_days=self.window_days,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_metric_policy(code: str, title: str) -> MetricPolicy:
    """Starts a metric policy in status idle."""
    return MetricPolicy(
        code=code,
        title=title,
        archived=False,
        budget=0.0,
        checksum="",
        label="",
        expires_at=0,
        window_days=0,
        job_id="",
        status=MetricPolicyStatus.IDLE,
    )


class MetricPolicyRule(Protocol):
    """A rule a metric policy must pass. Check returns its problems, or none."""

    def check(self, item: MetricPolicy) -> list[str]: ...


@dataclass
class MetricPolicyChecksumLengthRule:
    max_length: int

    def check(self, item: MetricPolicy) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MetricPolicyRequiredLabelRule:
    message: str

    def check(self, item: MetricPolicy) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class MetricPolicyRequiredTitleRule:
    message: str

    def check(self, item: MetricPolicy) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class MetricPolicyLabelLengthRule:
    max_length: int

    def check(self, item: MetricPolicy) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MetricPolicyArchivedGuardRule:
    limit: float

    def check(self, item: MetricPolicy) -> list[str]:
        if item.archived and item.budget > self.limit:
            return [f"budget {item.budget} exceeds {self.limit} while archived"]
        return []


@dataclass
class MetricPolicyValidator:
    """Runs every rule of a metric policy."""

    rules: list[MetricPolicyRule]

    def validate(self, item: MetricPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MetricPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MetricPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_metric_policy_validator() -> MetricPolicyValidator:
    return MetricPolicyValidator(
        rules=[MetricPolicyChecksumLengthRule(max_length=86400), MetricPolicyRequiredLabelRule(message="metric policy needs an entry"), MetricPolicyRequiredTitleRule(message="metric policy needs this field"), MetricPolicyLabelLengthRule(max_length=80), MetricPolicyArchivedGuardRule(limit=0.4)],
    )


class MetricPolicyStore(Protocol):
    """Keeps metric policies by code."""

    def find(self, code: str) -> MetricPolicy | None: ...

    def save(self, item: MetricPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MetricPolicy]: ...


@dataclass
class MemoryMetricPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MetricPolicy]
    order: list[str]

    def find(self, code: str) -> MetricPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MetricPolicy) -> None:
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

    def list(self) -> list[MetricPolicy]:
        out: list[MetricPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_metric_policy_store() -> MetricPolicyStore:
    return MemoryMetricPolicyStore(items={}, order=[])


@dataclass
class CachedMetricPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMetricPolicyStore
    entries: dict[str, MetricPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MetricPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MetricPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MetricPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MetricPolicy]:
        return self.inner.list()


def new_cached_metric_policy_store(inner: MemoryMetricPolicyStore, ttl: int, clock: Clock) -> MetricPolicyStore:
    return CachedMetricPolicyStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MetricPolicyQuery:
    """Selects metric policies. Empty fields match all."""

    title: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: MetricPolicy) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MetricPolicy]) -> list[MetricPolicy]:
        matched: list[MetricPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_metric_policies(store: MetricPolicyStore, query: MetricPolicyQuery) -> list[MetricPolicy]:
    return query.apply(store.list())


@dataclass
class MetricPolicyView:
    """How screens and exports show a metric policy."""

    code: str
    title: str
    archived_text: str
    budget: str
    checksum_text: str
    label: str
    expires_at: str
    window_days: str
    job_id: str
    status_label: str


def to_metric_policy_view(item: MetricPolicy) -> MetricPolicyView:
    return MetricPolicyView(
        code=item.code,
        title=item.title,
        archived_text=f"{item.archived}",
        budget=format(item.budget, ".2f"),
        checksum_text=item.checksum,
        label=item.label,
        expires_at=str(item.expires_at),
        window_days=str(item.window_days),
        job_id=item.job_id,
        status_label=f"{item.status}".upper(),
    )


def to_metric_policy_views(items: list[MetricPolicy]) -> list[MetricPolicyView]:
    views: list[MetricPolicyView] = []
    for item in items:
        views.append(to_metric_policy_view(item))
    return views


def sum_metric_policy_view(view: MetricPolicyView) -> float:
    parsed_budget = float(view.budget)
    parsed_expires_at = int(view.expires_at)
    parsed_window_days = int(view.window_days)
    return parsed_budget + float(parsed_expires_at) + float(parsed_window_days)


@dataclass
class MetricPolicyReport:
    """Totals of metric policies by title."""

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


def build_metric_policy_report(title: str, items: list[MetricPolicy], clock: Clock) -> MetricPolicyReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_exposure()
        counts[key] = counts.get(key, 0) + 1
    return MetricPolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class MetricPolicyWorkflow:
    """Moves metric policies through their life cycle and keeps a journal of what it did."""

    store: MetricPolicyStore
    validator: MetricPolicyValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(MetricPolicyStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"metric policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MetricPolicyStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_metric_policy_workflow(store: MetricPolicyStore, clock: Clock) -> MetricPolicyWorkflow:
    return MetricPolicyWorkflow(store=store, validator=default_metric_policy_validator(), clock=clock, journal=[])


def metric_policy_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def classify_metric_policy(score: float) -> str:
    """Names the band a metric policy score falls in."""
    if score < 8.6:
        return "low"
    if score < 52.2:
        return "minimal"
    if score < 85.1:
        return "ok"
    return "elevated"


def metric_policy_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def metric_policy_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.72
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
