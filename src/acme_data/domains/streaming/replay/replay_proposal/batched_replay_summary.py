"""Batched replay summaries: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class BatchedReplaySummaryStatus(StrEnum):
    """Where a batched replay summary is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class BatchedReplaySummary:
    """One batched replay summary, with what the planners need to act on it."""

    code: str
    title: str
    score: float
    label: str
    channel: str
    discount: float
    budget: float
    floor_value: float
    watermark: int
    status: BatchedReplaySummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedReplaySummaryStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: BatchedReplaySummaryStatus) -> bool:
        match self.status:
            case BatchedReplaySummaryStatus.CREATED:
                match next_:
                    case BatchedReplaySummaryStatus.RETIRED:
                        return True
                return False
            case BatchedReplaySummaryStatus.VALIDATED:
                match next_:
                    case BatchedReplaySummaryStatus.PUBLISHED | BatchedReplaySummaryStatus.RETIRED:
                        return True
                return False
            case BatchedReplaySummaryStatus.PUBLISHED:
                return next_ == BatchedReplaySummaryStatus.RETIRED
        return False

    def move_to(self, next_: BatchedReplaySummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched replay summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'batched replay summary'} {self.code}"

    def net_value(self) -> float:
        return round(self.budget - self.floor_value, 2)

    def copy(self) -> BatchedReplaySummary:
        return BatchedReplaySummary(
            code=self.code,
            title=self.title,
            score=self.score,
            label=self.label,
            channel=self.channel,
            discount=self.discount,
            budget=self.budget,
            floor_value=self.floor_value,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_batched_replay_summary(code: str, title: str) -> BatchedReplaySummary:
    """Starts a batched replay summary in status created."""
    return BatchedReplaySummary(
        code=code,
        title=title,
        score=0.0,
        label="",
        channel="",
        discount=0.0,
        budget=0.0,
        floor_value=0.0,
        watermark=0,
        status=BatchedReplaySummaryStatus.CREATED,
    )


class BatchedReplaySummaryRule(Protocol):
    """A rule a batched replay summary must pass. Check returns its problems, or none."""

    def check(self, item: BatchedReplaySummary) -> list[str]: ...


@dataclass
class BatchedReplaySummaryTitleLengthRule:
    max_length: int

    def check(self, item: BatchedReplaySummary) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedReplaySummaryRequiredTitleRule:
    message: str

    def check(self, item: BatchedReplaySummary) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedReplaySummaryCodePrefixRule:
    prefix: str

    def check(self, item: BatchedReplaySummary) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedReplaySummaryFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: BatchedReplaySummary) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedReplaySummaryCodeLengthRule:
    max_length: int

    def check(self, item: BatchedReplaySummary) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedReplaySummaryRequiredChannelRule:
    message: str

    def check(self, item: BatchedReplaySummary) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedReplaySummaryValidator:
    """Runs every rule of a batched replay summary."""

    rules: list[BatchedReplaySummaryRule]

    def validate(self, item: BatchedReplaySummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedReplaySummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedReplaySummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_replay_summary_validator() -> BatchedReplaySummaryValidator:
    return BatchedReplaySummaryValidator(
        rules=[BatchedReplaySummaryTitleLengthRule(max_length=86400), BatchedReplaySummaryRequiredTitleRule(message="batched replay summary needs a value"), BatchedReplaySummaryCodePrefixRule(prefix="REF"), BatchedReplaySummaryFloorValueRangeRule(min=5.3, max=2485.3), BatchedReplaySummaryCodeLengthRule(max_length=255), BatchedReplaySummaryRequiredChannelRule(message="batched replay summary needs this field")],
    )


class BatchedReplaySummaryStore(Protocol):
    """Keeps batched replay summaries by code."""

    def find(self, code: str) -> BatchedReplaySummary | None: ...

    def save(self, item: BatchedReplaySummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedReplaySummary]: ...


@dataclass
class MemoryBatchedReplaySummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedReplaySummary]
    order: list[str]

    def find(self, code: str) -> BatchedReplaySummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedReplaySummary) -> None:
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

    def list(self) -> list[BatchedReplaySummary]:
        out: list[BatchedReplaySummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_replay_summary_store() -> BatchedReplaySummaryStore:
    return MemoryBatchedReplaySummaryStore(items={}, order=[])


@dataclass
class CachedBatchedReplaySummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedReplaySummaryStore
    entries: dict[str, BatchedReplaySummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedReplaySummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedReplaySummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedReplaySummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedReplaySummary]:
        return self.inner.list()


def new_cached_batched_replay_summary_store(
    inner: MemoryBatchedReplaySummaryStore,
    ttl: int,
    clock: Clock,
) -> BatchedReplaySummaryStore:
    return CachedBatchedReplaySummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedReplaySummaryQuery:
    """Selects batched replay summaries. Empty fields match all."""

    channel: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedReplaySummary) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedReplaySummary]) -> list[BatchedReplaySummary]:
        matched: list[BatchedReplaySummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_replay_summaries(
    store: BatchedReplaySummaryStore,
    query: BatchedReplaySummaryQuery,
) -> list[BatchedReplaySummary]:
    return query.apply(store.list())


@dataclass
class BatchedReplaySummaryView:
    """How screens and exports show a batched replay summary."""

    code: str
    title: str
    score: str
    label_text: str
    channel: str
    discount_text: str
    budget_text: str
    floor_value: str
    watermark: str
    status_label: str


def to_batched_replay_summary_view(item: BatchedReplaySummary) -> BatchedReplaySummaryView:
    return BatchedReplaySummaryView(
        code=truncate(item.code, 64),
        title=item.title,
        score=format(item.score, ".2f"),
        label_text=item.label,
        channel=item.channel,
        discount_text=format(item.discount, ".2f"),
        budget_text=format(item.budget, ".2f"),
        floor_value=format(item.floor_value, ".2f"),
        watermark=str(item.watermark),
        status_label=f"{item.status}".upper(),
    )


def to_batched_replay_summary_views(items: list[BatchedReplaySummary]) -> list[BatchedReplaySummaryView]:
    views: list[BatchedReplaySummaryView] = []
    for item in items:
        views.append(to_batched_replay_summary_view(item))
    return views


def sum_batched_replay_summary_view(view: BatchedReplaySummaryView) -> float:
    parsed_score = float(view.score)
    parsed_discount = float(view.discount_text)
    parsed_budget = float(view.budget_text)
    return parsed_score + parsed_discount + parsed_budget


@dataclass
class BatchedReplaySummaryService:
    """Moves batched replay summaries through their life cycle and keeps a journal of what it did."""

    store: BatchedReplaySummaryStore
    validator: BatchedReplaySummaryValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched replay summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedReplaySummaryStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched replay summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedReplaySummaryStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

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


def new_batched_replay_summary_service(
    store: BatchedReplaySummaryStore,
    clock: Clock,
) -> BatchedReplaySummaryService:
    return BatchedReplaySummaryService(
        store=store,
        validator=default_batched_replay_summary_validator(),
        clock=clock,
        journal=[],
    )


def normalize_batched_replay_summary_code(code: str) -> str:
    """Puts a batched replay summary code in its canonical BRS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BRS-"):
        return clean
    return f"BRS-{clean.replace(' ', '-')}"


def batched_replay_summary_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.13
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
