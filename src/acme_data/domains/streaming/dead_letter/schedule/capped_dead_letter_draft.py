"""Capped dead letter drafts: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.topic.batch.primary_topic_reservation import primary_topic_reservation_bucket
from acme_data.domains.streaming.topic.batch.rolling_topic_plan import RollingTopicPlan
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CappedDeadLetterDraftStatus(StrEnum):
    """Where a capped dead letter draft is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class CappedDeadLetterDraft:
    """One capped dead letter draft, with what the planners need to act on it."""

    code: str
    name: str
    capacity: int
    ends_at: int
    version: int
    score: float
    owner_id: str
    status: CappedDeadLetterDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedDeadLetterDraftStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: CappedDeadLetterDraftStatus) -> bool:
        match self.status:
            case CappedDeadLetterDraftStatus.PLANNED:
                return next_ == CappedDeadLetterDraftStatus.COMPLETED
            case CappedDeadLetterDraftStatus.SCHEDULED:
                match next_:
                    case CappedDeadLetterDraftStatus.COMPLETED | CappedDeadLetterDraftStatus.CANCELLED:
                        return True
                return False
            case CappedDeadLetterDraftStatus.IN_PROGRESS:
                match next_:
                    case CappedDeadLetterDraftStatus.COMPLETED:
                        return True
                return False
            case CappedDeadLetterDraftStatus.COMPLETED:
                match next_:
                    case CappedDeadLetterDraftStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedDeadLetterDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped dead letter draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def net_exposure(self) -> float:
        return round(self.score + float(self.capacity), 2)

    def copy(self) -> CappedDeadLetterDraft:
        return CappedDeadLetterDraft(
            code=self.code,
            name=self.name,
            capacity=self.capacity,
            ends_at=self.ends_at,
            version=self.version,
            score=self.score,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_capped_dead_letter_draft(code: str, name: str) -> CappedDeadLetterDraft:
    """Starts a capped dead letter draft in status planned."""
    return CappedDeadLetterDraft(
        code=code,
        name=name,
        capacity=0,
        ends_at=0,
        version=0,
        score=0.0,
        owner_id="",
        status=CappedDeadLetterDraftStatus.PLANNED,
    )


class CappedDeadLetterDraftRule(Protocol):
    """A rule a capped dead letter draft must pass. Check returns its problems, or none."""

    def check(self, item: CappedDeadLetterDraft) -> list[str]: ...


@dataclass
class CappedDeadLetterDraftCodePrefixRule:
    prefix: str

    def check(self, item: CappedDeadLetterDraft) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedDeadLetterDraftRequiredNameRule:
    message: str

    def check(self, item: CappedDeadLetterDraft) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedDeadLetterDraftRequiredOwnerIdRule:
    message: str

    def check(self, item: CappedDeadLetterDraft) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedDeadLetterDraftScoreRangeRule:
    min: float
    max: float

    def check(self, item: CappedDeadLetterDraft) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedDeadLetterDraftValidator:
    """Runs every rule of a capped dead letter draft."""

    rules: list[CappedDeadLetterDraftRule]

    def validate(self, item: CappedDeadLetterDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedDeadLetterDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedDeadLetterDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_dead_letter_draft_validator() -> CappedDeadLetterDraftValidator:
    return CappedDeadLetterDraftValidator(
        rules=[CappedDeadLetterDraftCodePrefixRule(prefix="ACM"), CappedDeadLetterDraftRequiredNameRule(message="capped dead letter draft needs this field"), CappedDeadLetterDraftRequiredOwnerIdRule(message="capped dead letter draft needs this field"), CappedDeadLetterDraftScoreRangeRule(min=8.0, max=1207.1)],
    )


class CappedDeadLetterDraftStore(Protocol):
    """Keeps capped dead letter drafts by code."""

    def find(self, code: str) -> CappedDeadLetterDraft | None: ...

    def save(self, item: CappedDeadLetterDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedDeadLetterDraft]: ...


@dataclass
class MemoryCappedDeadLetterDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedDeadLetterDraft]
    order: list[str]

    def find(self, code: str) -> CappedDeadLetterDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedDeadLetterDraft) -> None:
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

    def list(self) -> list[CappedDeadLetterDraft]:
        out: list[CappedDeadLetterDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_dead_letter_draft_store() -> CappedDeadLetterDraftStore:
    return MemoryCappedDeadLetterDraftStore(items={}, order=[])


@dataclass
class CachedCappedDeadLetterDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedDeadLetterDraftStore
    entries: dict[str, CappedDeadLetterDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedDeadLetterDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedDeadLetterDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedDeadLetterDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedDeadLetterDraft]:
        return self.inner.list()


def new_cached_capped_dead_letter_draft_store(
    inner: MemoryCappedDeadLetterDraftStore,
    ttl: int,
    clock: Clock,
) -> CappedDeadLetterDraftStore:
    return CachedCappedDeadLetterDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedDeadLetterDraftQuery:
    """Selects capped dead letter drafts. Empty fields match all."""

    name: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedDeadLetterDraft) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedDeadLetterDraft]) -> list[CappedDeadLetterDraft]:
        matched: list[CappedDeadLetterDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_dead_letter_drafts(
    store: CappedDeadLetterDraftStore,
    query: CappedDeadLetterDraftQuery,
) -> list[CappedDeadLetterDraft]:
    return query.apply(store.list())


@dataclass
class CappedDeadLetterDraftView:
    """How screens and exports show a capped dead letter draft."""

    code_text: str
    name: str
    capacity: str
    ends_at: str
    version_text: str
    score: str
    owner_id_text: str
    status_label: str


def to_capped_dead_letter_draft_view(item: CappedDeadLetterDraft) -> CappedDeadLetterDraftView:
    return CappedDeadLetterDraftView(
        code_text=item.code,
        name=item.name,
        capacity=str(item.capacity),
        ends_at=str(item.ends_at),
        version_text=str(item.version),
        score=format(item.score, ".2f"),
        owner_id_text=truncate(item.owner_id, 64),
        status_label=f"{item.status}".upper(),
    )


def to_capped_dead_letter_draft_views(items: list[CappedDeadLetterDraft]) -> list[CappedDeadLetterDraftView]:
    views: list[CappedDeadLetterDraftView] = []
    for item in items:
        views.append(to_capped_dead_letter_draft_view(item))
    return views


def sum_capped_dead_letter_draft_view(view: CappedDeadLetterDraftView) -> float:
    parsed_capacity = int(view.capacity)
    parsed_ends_at = int(view.ends_at)
    parsed_version = int(view.version_text)
    return float(parsed_capacity) + float(parsed_ends_at) + float(parsed_version)


@dataclass
class CappedDeadLetterDraftReport:
    """Totals of capped dead letter drafts by name."""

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


def build_capped_dead_letter_draft_report(
    title: str,
    items: list[CappedDeadLetterDraft],
    clock: Clock,
) -> CappedDeadLetterDraftReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_exposure()
        counts[key] = counts.get(key, 0) + 1
    return CappedDeadLetterDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CappedDeadLetterDraftManager:
    """Moves capped dead letter drafts through their life cycle and keeps a journal of what it did."""

    store: CappedDeadLetterDraftStore
    validator: CappedDeadLetterDraftValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped dead letter draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedDeadLetterDraftStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped dead letter draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedDeadLetterDraftStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_capped_dead_letter_draft_manager(
    store: CappedDeadLetterDraftStore,
    clock: Clock,
) -> CappedDeadLetterDraftManager:
    return CappedDeadLetterDraftManager(
        store=store,
        validator=default_capped_dead_letter_draft_validator(),
        clock=clock,
        journal=[],
    )


def capped_dead_letter_draft_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def probe_capped_dead_letter_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-dead-letter-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def capped_dead_letter_draft_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def normalize_capped_dead_letter_draft_code(code: str) -> str:
    """Puts a capped dead letter draft code in its canonical CDLD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CDLD-"):
        return clean
    return f"CDLD-{clean.replace(' ', '-')}"


def summarize_rolling_topic_plans_for_draft(items: list[RollingTopicPlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_capped_dead_letter_drafts_from_plan(items: list[RollingTopicPlan]) -> list[CappedDeadLetterDraft]:
    out: list[CappedDeadLetterDraft] = []
    for item in items:
        derived = new_capped_dead_letter_draft(item.code + "-copy", item.label())
        out.append(derived)
    return out


def summarize_capped_dead_letter_draft(item: CappedDeadLetterDraft) -> str:
    return primary_topic_reservation_bucket(item.net_exposure())
