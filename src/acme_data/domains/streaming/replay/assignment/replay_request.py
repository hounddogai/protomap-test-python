"""Replay requests: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ReplayRequestStatus(StrEnum):
    """Where a replay request is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ReplayRequest:
    """The record of a replay request and its current status."""

    code: str
    name: str
    sequence: int
    channel: str
    ratio: float
    row_count: int
    notes: str
    threshold: float
    status: ReplayRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ReplayRequestStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ReplayRequestStatus) -> bool:
        match self.status:
            case ReplayRequestStatus.IDLE:
                return next_ == ReplayRequestStatus.WARMING or next_ == ReplayRequestStatus.STOPPED
            case ReplayRequestStatus.WARMING:
                return next_ == ReplayRequestStatus.DRAINING
            case ReplayRequestStatus.READY:
                return next_ == ReplayRequestStatus.DRAINING
            case ReplayRequestStatus.DRAINING:
                match next_:
                    case ReplayRequestStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ReplayRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"replay request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def adjusted_exposure(self) -> float:
        return round(float(self.row_count) + self.threshold, 2)

    def copy(self) -> ReplayRequest:
        return ReplayRequest(
            code=self.code,
            name=self.name,
            sequence=self.sequence,
            channel=self.channel,
            ratio=self.ratio,
            row_count=self.row_count,
            notes=self.notes,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_replay_request(code: str, name: str) -> ReplayRequest:
    """Starts a replay request in status idle."""
    return ReplayRequest(
        code=code,
        name=name,
        sequence=0,
        channel="",
        ratio=0.0,
        row_count=0,
        notes="",
        threshold=0.0,
        status=ReplayRequestStatus.IDLE,
    )


class ReplayRequestRule(Protocol):
    """A rule a replay request must pass. Check returns its problems, or none."""

    def check(self, item: ReplayRequest) -> list[str]: ...


@dataclass
class ReplayRequestNameLengthRule:
    max_length: int

    def check(self, item: ReplayRequest) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ReplayRequestRequiredNotesRule:
    message: str

    def check(self, item: ReplayRequest) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplayRequestRequiredNameRule:
    message: str

    def check(self, item: ReplayRequest) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplayRequestNotesLengthRule:
    max_length: int

    def check(self, item: ReplayRequest) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ReplayRequestAllowedChannelRule:
    allowed: list[str]

    def check(self, item: ReplayRequest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.channel) in self.allowed:
            return [f"channel {item.channel} is below minimum"]
        return []


@dataclass
class ReplayRequestValidator:
    """Runs every rule of a replay request."""

    rules: list[ReplayRequestRule]

    def validate(self, item: ReplayRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ReplayRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ReplayRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_replay_request_validator() -> ReplayRequestValidator:
    return ReplayRequestValidator(
        rules=[ReplayRequestNameLengthRule(max_length=255), ReplayRequestRequiredNotesRule(message="replay request needs an entry"), ReplayRequestRequiredNameRule(message="replay request needs an entry"), ReplayRequestNotesLengthRule(max_length=255), ReplayRequestAllowedChannelRule(allowed=["manual", "primary", "seasonal"])],
    )


class ReplayRequestStore(Protocol):
    """Keeps replay requests by code."""

    def find(self, code: str) -> ReplayRequest | None: ...

    def save(self, item: ReplayRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ReplayRequest]: ...


@dataclass
class MemoryReplayRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ReplayRequest]
    order: list[str]

    def find(self, code: str) -> ReplayRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ReplayRequest) -> None:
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

    def list(self) -> list[ReplayRequest]:
        out: list[ReplayRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_replay_request_store() -> ReplayRequestStore:
    return MemoryReplayRequestStore(items={}, order=[])


@dataclass
class CachedReplayRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryReplayRequestStore
    entries: dict[str, ReplayRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ReplayRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ReplayRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ReplayRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ReplayRequest]:
        return self.inner.list()


def new_cached_replay_request_store(inner: MemoryReplayRequestStore, ttl: int, clock: Clock) -> ReplayRequestStore:
    return CachedReplayRequestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ReplayRequestQuery:
    """Selects replay requests. Empty fields match all."""

    channel: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: ReplayRequest) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ReplayRequest]) -> list[ReplayRequest]:
        matched: list[ReplayRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_replay_requests(store: ReplayRequestStore, query: ReplayRequestQuery) -> list[ReplayRequest]:
    return query.apply(store.list())


@dataclass
class ReplayRequestView:
    """How screens and exports show a replay request."""

    code_text: str
    name_text: str
    sequence: str
    channel_text: str
    ratio: str
    row_count_text: str
    notes: str
    threshold: str
    status_label: str


def to_replay_request_view(item: ReplayRequest) -> ReplayRequestView:
    return ReplayRequestView(
        code_text=item.code,
        name_text=truncate(item.name, 40),
        sequence=str(item.sequence),
        channel_text=truncate(item.channel, 64),
        ratio=format(item.ratio, ".2f"),
        row_count_text=str(item.row_count),
        notes=truncate(item.notes, 40),
        threshold=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_replay_request_views(items: list[ReplayRequest]) -> list[ReplayRequestView]:
    views: list[ReplayRequestView] = []
    for item in items:
        views.append(to_replay_request_view(item))
    return views


def sum_replay_request_view(view: ReplayRequestView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_ratio = float(view.ratio)
    parsed_row_count = int(view.row_count_text)
    return float(parsed_sequence) + parsed_ratio + float(parsed_row_count)


@dataclass
class ReplayRequestReport:
    """Totals of replay requests by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_replay_request_report(title: str, items: list[ReplayRequest], clock: Clock) -> ReplayRequestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return ReplayRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ReplayRequestManager:
    """Moves replay requests through their life cycle and keeps a journal of what it did."""

    store: ReplayRequestStore
    validator: ReplayRequestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"replay request {code} not found")
        self.validator.require_valid(item)
        item.move_to(ReplayRequestStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"replay request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ReplayRequestStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_replay_request_manager(store: ReplayRequestStore, clock: Clock) -> ReplayRequestManager:
    return ReplayRequestManager(store=store, validator=default_replay_request_validator(), clock=clock, journal=[])


def replay_request_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.03
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def replay_request_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def probe_replay_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("replay-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
