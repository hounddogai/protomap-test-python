"""Pending replay variances: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.dead_letter.batch.dead_letter_cycle import dead_letter_cycle_bucket
from acme_data.domains.streaming.dead_letter.batch.tiered_dead_letter_score import TieredDeadLetterScore
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PendingReplayVarianceStatus(StrEnum):
    """Where a pending replay variance is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PendingReplayVariance:
    """The record of a pending replay variance and its current status."""

    code: str
    name: str
    margin: float
    timezone: str
    attempts: int
    reviewer: str
    status: PendingReplayVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingReplayVarianceStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PendingReplayVarianceStatus) -> bool:
        match self.status:
            case PendingReplayVarianceStatus.PLANNED:
                match next_:
                    case PendingReplayVarianceStatus.SCHEDULED | PendingReplayVarianceStatus.CANCELLED:
                        return True
                return False
            case PendingReplayVarianceStatus.SCHEDULED:
                return next_ == PendingReplayVarianceStatus.IN_PROGRESS
            case PendingReplayVarianceStatus.IN_PROGRESS:
                match next_:
                    case PendingReplayVarianceStatus.COMPLETED:
                        return True
                return False
            case PendingReplayVarianceStatus.COMPLETED:
                match next_:
                    case PendingReplayVarianceStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingReplayVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending replay variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def effective_total(self) -> float:
        return round(float(self.attempts) * self.margin, 2)

    def copy(self) -> PendingReplayVariance:
        return PendingReplayVariance(
            code=self.code,
            name=self.name,
            margin=self.margin,
            timezone=self.timezone,
            attempts=self.attempts,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_pending_replay_variance(code: str, name: str) -> PendingReplayVariance:
    """Starts a pending replay variance in status planned."""
    return PendingReplayVariance(
        code=code,
        name=name,
        margin=0.0,
        timezone="",
        attempts=0,
        reviewer="",
        status=PendingReplayVarianceStatus.PLANNED,
    )


class PendingReplayVarianceRule(Protocol):
    """A rule a pending replay variance must pass. Check returns its problems, or none."""

    def check(self, item: PendingReplayVariance) -> list[str]: ...


@dataclass
class PendingReplayVarianceAllowedNameRule:
    allowed: list[str]

    def check(self, item: PendingReplayVariance) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is blocked"]
        return []


@dataclass
class PendingReplayVarianceCodePrefixRule:
    prefix: str

    def check(self, item: PendingReplayVariance) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingReplayVarianceRequiredReviewerRule:
    message: str

    def check(self, item: PendingReplayVariance) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingReplayVarianceRequiredCodeRule:
    message: str

    def check(self, item: PendingReplayVariance) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingReplayVarianceCodeLengthRule:
    max_length: int

    def check(self, item: PendingReplayVariance) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingReplayVarianceNameLengthRule:
    max_length: int

    def check(self, item: PendingReplayVariance) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingReplayVarianceValidator:
    """Runs every rule of a pending replay variance."""

    rules: list[PendingReplayVarianceRule]

    def validate(self, item: PendingReplayVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingReplayVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingReplayVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_replay_variance_validator() -> PendingReplayVarianceValidator:
    return PendingReplayVarianceValidator(
        rules=[PendingReplayVarianceAllowedNameRule(allowed=["rolling"]), PendingReplayVarianceCodePrefixRule(prefix="REF"), PendingReplayVarianceRequiredReviewerRule(message="pending replay variance needs an entry"), PendingReplayVarianceRequiredCodeRule(message="pending replay variance needs an entry"), PendingReplayVarianceCodeLengthRule(max_length=120), PendingReplayVarianceNameLengthRule(max_length=1000)],
    )


class PendingReplayVarianceStore(Protocol):
    """Keeps pending replay variances by code."""

    def find(self, code: str) -> PendingReplayVariance | None: ...

    def save(self, item: PendingReplayVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingReplayVariance]: ...


@dataclass
class MemoryPendingReplayVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingReplayVariance]
    order: list[str]

    def find(self, code: str) -> PendingReplayVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingReplayVariance) -> None:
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

    def list(self) -> list[PendingReplayVariance]:
        out: list[PendingReplayVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_replay_variance_store() -> PendingReplayVarianceStore:
    return MemoryPendingReplayVarianceStore(items={}, order=[])


@dataclass
class CachedPendingReplayVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingReplayVarianceStore
    entries: dict[str, PendingReplayVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingReplayVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingReplayVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingReplayVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingReplayVariance]:
        return self.inner.list()


def new_cached_pending_replay_variance_store(
    inner: MemoryPendingReplayVarianceStore,
    ttl: int,
    clock: Clock,
) -> PendingReplayVarianceStore:
    return CachedPendingReplayVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingReplayVarianceQuery:
    """Selects pending replay variances. Empty fields match all."""

    name: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingReplayVariance) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingReplayVariance]) -> list[PendingReplayVariance]:
        matched: list[PendingReplayVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_replay_variances(
    store: PendingReplayVarianceStore,
    query: PendingReplayVarianceQuery,
) -> list[PendingReplayVariance]:
    return query.apply(store.list())


@dataclass
class PendingReplayVarianceView:
    """How screens and exports show a pending replay variance."""

    code: str
    name: str
    margin: str
    timezone: str
    attempts_text: str
    reviewer: str
    status_label: str


def to_pending_replay_variance_view(item: PendingReplayVariance) -> PendingReplayVarianceView:
    return PendingReplayVarianceView(
        code=item.code,
        name=item.name,
        margin=format(item.margin, ".2f"),
        timezone=item.timezone,
        attempts_text=str(item.attempts),
        reviewer=truncate(item.reviewer, 120),
        status_label=f"{item.status}".upper(),
    )


def to_pending_replay_variance_views(items: list[PendingReplayVariance]) -> list[PendingReplayVarianceView]:
    views: list[PendingReplayVarianceView] = []
    for item in items:
        views.append(to_pending_replay_variance_view(item))
    return views


def sum_pending_replay_variance_view(view: PendingReplayVarianceView) -> float:
    parsed_margin = float(view.margin)
    parsed_attempts = int(view.attempts_text)
    return parsed_margin + float(parsed_attempts)


@dataclass
class PendingReplayVarianceReport:
    """Totals of pending replay variances by name."""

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


def build_pending_replay_variance_report(
    title: str,
    items: list[PendingReplayVariance],
    clock: Clock,
) -> PendingReplayVarianceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return PendingReplayVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PendingReplayVarianceCoordinator:
    """Moves pending replay variances through their life cycle and keeps a journal of what it did."""

    store: PendingReplayVarianceStore
    validator: PendingReplayVarianceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending replay variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingReplayVarianceStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending replay variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingReplayVarianceStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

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


def new_pending_replay_variance_coordinator(
    store: PendingReplayVarianceStore,
    clock: Clock,
) -> PendingReplayVarianceCoordinator:
    return PendingReplayVarianceCoordinator(
        store=store,
        validator=default_pending_replay_variance_validator(),
        clock=clock,
        journal=[],
    )


def classify_pending_replay_variance(score: float) -> str:
    """Names the band a pending replay variance score falls in."""
    if score < 31.6:
        return "high"
    if score < 83.5:
        return "critical"
    return "elevated"


def probe_pending_replay_variance() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-replay-variance")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_tiered_dead_letter_scores_for_variance(items: list[TieredDeadLetterScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_pending_replay_variances_from_score(items: list[TieredDeadLetterScore]) -> list[PendingReplayVariance]:
    out: list[PendingReplayVariance] = []
    for item in items:
        derived = new_pending_replay_variance(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def resolve_pending_replay_variance(item: PendingReplayVariance) -> str:
    return dead_letter_cycle_bucket(item.effective_total())
