"""View batches: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ViewBatchStatus(StrEnum):
    """Where a view batch is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ViewBatch:
    """The record of a view batch and its current status."""

    code: str
    label: str
    ratio: float
    job_id: str
    sample_rate: float
    description: str
    expires_at: int
    locale: str
    status: ViewBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ViewBatchStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ViewBatchStatus) -> bool:
        match self.status:
            case ViewBatchStatus.IDLE:
                return next_ == ViewBatchStatus.WARMING
            case ViewBatchStatus.WARMING:
                match next_:
                    case ViewBatchStatus.DRAINING:
                        return True
                return False
            case ViewBatchStatus.READY:
                match next_:
                    case ViewBatchStatus.STOPPED:
                        return True
                return False
            case ViewBatchStatus.DRAINING:
                match next_:
                    case ViewBatchStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ViewBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"view batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def projected_exposure(self) -> float:
        return round(self.ratio - float(self.expires_at), 2)

    def copy(self) -> ViewBatch:
        return ViewBatch(
            code=self.code,
            label=self.label,
            ratio=self.ratio,
            job_id=self.job_id,
            sample_rate=self.sample_rate,
            description=self.description,
            expires_at=self.expires_at,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_view_batch(code: str, label: str) -> ViewBatch:
    """Starts a view batch in status idle."""
    return ViewBatch(
        code=code,
        label=label,
        ratio=0.0,
        job_id="",
        sample_rate=0.0,
        description="",
        expires_at=0,
        locale="",
        status=ViewBatchStatus.IDLE,
    )


class ViewBatchRule(Protocol):
    """A rule a view batch must pass. Check returns its problems, or none."""

    def check(self, item: ViewBatch) -> list[str]: ...


@dataclass
class ViewBatchCodeLengthRule:
    max_length: int

    def check(self, item: ViewBatch) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ViewBatchJobIdLengthRule:
    max_length: int

    def check(self, item: ViewBatch) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ViewBatchRequiredCodeRule:
    message: str

    def check(self, item: ViewBatch) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ViewBatchValidator:
    """Runs every rule of a view batch."""

    rules: list[ViewBatchRule]

    def validate(self, item: ViewBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ViewBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ViewBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_view_batch_validator() -> ViewBatchValidator:
    return ViewBatchValidator(
        rules=[ViewBatchCodeLengthRule(max_length=32), ViewBatchJobIdLengthRule(max_length=255), ViewBatchRequiredCodeRule(message="view batch needs a value")],
    )


class ViewBatchStore(Protocol):
    """Keeps view batches by code."""

    def find(self, code: str) -> ViewBatch | None: ...

    def save(self, item: ViewBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ViewBatch]: ...


@dataclass
class MemoryViewBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ViewBatch]
    order: list[str]

    def find(self, code: str) -> ViewBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ViewBatch) -> None:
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

    def list(self) -> list[ViewBatch]:
        out: list[ViewBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_view_batch_store() -> ViewBatchStore:
    return MemoryViewBatchStore(items={}, order=[])


@dataclass
class CachedViewBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryViewBatchStore
    entries: dict[str, ViewBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ViewBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ViewBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ViewBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ViewBatch]:
        return self.inner.list()


def new_cached_view_batch_store(inner: MemoryViewBatchStore, ttl: int, clock: Clock) -> ViewBatchStore:
    return CachedViewBatchStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ViewBatchQuery:
    """Selects view batches. Empty fields match all."""

    locale: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: ViewBatch) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ViewBatch]) -> list[ViewBatch]:
        matched: list[ViewBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_view_batches(store: ViewBatchStore, query: ViewBatchQuery) -> list[ViewBatch]:
    return query.apply(store.list())


@dataclass
class ViewBatchView:
    """How screens and exports show a view batch."""

    code: str
    label: str
    ratio: str
    job_id: str
    sample_rate: str
    description: str
    expires_at_text: str
    locale: str
    status_label: str


def to_view_batch_view(item: ViewBatch) -> ViewBatchView:
    return ViewBatchView(
        code=truncate(item.code, 64),
        label=item.label,
        ratio=format(item.ratio, ".2f"),
        job_id=truncate(item.job_id, 80),
        sample_rate=format(item.sample_rate, ".2f"),
        description=truncate(item.description, 40),
        expires_at_text=str(item.expires_at),
        locale=item.locale,
        status_label=f"{item.status}".upper(),
    )


def to_view_batch_views(items: list[ViewBatch]) -> list[ViewBatchView]:
    views: list[ViewBatchView] = []
    for item in items:
        views.append(to_view_batch_view(item))
    return views


def sum_view_batch_view(view: ViewBatchView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_sample_rate = float(view.sample_rate)
    parsed_expires_at = int(view.expires_at_text)
    return parsed_ratio + parsed_sample_rate + float(parsed_expires_at)


@dataclass
class ViewBatchService:
    """Moves view batches through their life cycle and keeps a journal of what it did."""

    store: ViewBatchStore
    validator: ViewBatchValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"view batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(ViewBatchStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"view batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ViewBatchStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_view_batch_service(store: ViewBatchStore, clock: Clock) -> ViewBatchService:
    return ViewBatchService(store=store, validator=default_view_batch_validator(), clock=clock, journal=[])


def normalize_view_batch_code(code: str) -> str:
    """Puts a view batch code in its canonical VB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("VB-"):
        return clean
    return f"VB-{clean.replace(' ', '-')}"


def classify_view_batch(score: float) -> str:
    """Names the band a view batch score falls in."""
    if score < 19.8:
        return "watch"
    if score < 41.6:
        return "high"
    if score < 46.8:
        return "low"
    if score < 51.3:
        return "ok"
    return "minimal"


def probe_view_batch() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("view-batch")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def view_batch_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60
