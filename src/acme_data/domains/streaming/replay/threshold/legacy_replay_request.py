"""Legacy replay requests: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyReplayRequestStatus(StrEnum):
    """Where a legacy replay request is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LegacyReplayRequest:
    """A legacy replay request as the replay team keeps it."""

    code: str
    label: str
    margin: float
    watermark: int
    freshness_hours: int
    ends_at: int
    owner_id: str
    checksum: str
    status: LegacyReplayRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyReplayRequestStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LegacyReplayRequestStatus) -> bool:
        match self.status:
            case LegacyReplayRequestStatus.OPEN:
                match next_:
                    case LegacyReplayRequestStatus.RESOLVED:
                        return True
                return False
            case LegacyReplayRequestStatus.IN_REVIEW:
                match next_:
                    case LegacyReplayRequestStatus.REOPENED | LegacyReplayRequestStatus.ARCHIVED:
                        return True
                return False
            case LegacyReplayRequestStatus.RESOLVED:
                return next_ == LegacyReplayRequestStatus.ARCHIVED
            case LegacyReplayRequestStatus.REOPENED:
                match next_:
                    case LegacyReplayRequestStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyReplayRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy replay request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def net_volume(self) -> float:
        return round(float(self.freshness_hours) + self.margin, 2)

    def copy(self) -> LegacyReplayRequest:
        return LegacyReplayRequest(
            code=self.code,
            label=self.label,
            margin=self.margin,
            watermark=self.watermark,
            freshness_hours=self.freshness_hours,
            ends_at=self.ends_at,
            owner_id=self.owner_id,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_legacy_replay_request(code: str, label: str) -> LegacyReplayRequest:
    """Starts a legacy replay request in status open."""
    return LegacyReplayRequest(
        code=code,
        label=label,
        margin=0.0,
        watermark=0,
        freshness_hours=0,
        ends_at=0,
        owner_id="",
        checksum="",
        status=LegacyReplayRequestStatus.OPEN,
    )


class LegacyReplayRequestRule(Protocol):
    """A rule a legacy replay request must pass. Check returns its problems, or none."""

    def check(self, item: LegacyReplayRequest) -> list[str]: ...


@dataclass
class LegacyReplayRequestMarginRangeRule:
    min: float
    max: float

    def check(self, item: LegacyReplayRequest) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyReplayRequestRequiredChecksumRule:
    message: str

    def check(self, item: LegacyReplayRequest) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyReplayRequestLabelLengthRule:
    max_length: int

    def check(self, item: LegacyReplayRequest) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyReplayRequestValidator:
    """Runs every rule of a legacy replay request."""

    rules: list[LegacyReplayRequestRule]

    def validate(self, item: LegacyReplayRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyReplayRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyReplayRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_replay_request_validator() -> LegacyReplayRequestValidator:
    return LegacyReplayRequestValidator(
        rules=[LegacyReplayRequestMarginRangeRule(min=8.1, max=784.0), LegacyReplayRequestRequiredChecksumRule(message="legacy replay request needs a value"), LegacyReplayRequestLabelLengthRule(max_length=3600)],
    )


class LegacyReplayRequestStore(Protocol):
    """Keeps legacy replay requests by code."""

    def find(self, code: str) -> LegacyReplayRequest | None: ...

    def save(self, item: LegacyReplayRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyReplayRequest]: ...


@dataclass
class MemoryLegacyReplayRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyReplayRequest]
    order: list[str]

    def find(self, code: str) -> LegacyReplayRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyReplayRequest) -> None:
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

    def list(self) -> list[LegacyReplayRequest]:
        out: list[LegacyReplayRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_replay_request_store() -> LegacyReplayRequestStore:
    return MemoryLegacyReplayRequestStore(items={}, order=[])


@dataclass
class CachedLegacyReplayRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyReplayRequestStore
    entries: dict[str, LegacyReplayRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyReplayRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyReplayRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyReplayRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyReplayRequest]:
        return self.inner.list()


def new_cached_legacy_replay_request_store(
    inner: MemoryLegacyReplayRequestStore,
    ttl: int,
    clock: Clock,
) -> LegacyReplayRequestStore:
    return CachedLegacyReplayRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyReplayRequestQuery:
    """Selects legacy replay requests. Empty fields match all."""

    label: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyReplayRequest) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyReplayRequest]) -> list[LegacyReplayRequest]:
        matched: list[LegacyReplayRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_replay_requests(
    store: LegacyReplayRequestStore,
    query: LegacyReplayRequestQuery,
) -> list[LegacyReplayRequest]:
    return query.apply(store.list())


@dataclass
class LegacyReplayRequestView:
    """How screens and exports show a legacy replay request."""

    code: str
    label: str
    margin_text: str
    watermark_text: str
    freshness_hours_text: str
    ends_at: str
    owner_id: str
    checksum: str
    status_label: str


def to_legacy_replay_request_view(item: LegacyReplayRequest) -> LegacyReplayRequestView:
    return LegacyReplayRequestView(
        code=item.code,
        label=item.label,
        margin_text=format(item.margin, ".2f"),
        watermark_text=str(item.watermark),
        freshness_hours_text=str(item.freshness_hours),
        ends_at=str(item.ends_at),
        owner_id=item.owner_id,
        checksum=item.checksum,
        status_label=f"{item.status}".upper(),
    )


def to_legacy_replay_request_views(items: list[LegacyReplayRequest]) -> list[LegacyReplayRequestView]:
    views: list[LegacyReplayRequestView] = []
    for item in items:
        views.append(to_legacy_replay_request_view(item))
    return views


def sum_legacy_replay_request_view(view: LegacyReplayRequestView) -> float:
    parsed_margin = float(view.margin_text)
    parsed_watermark = int(view.watermark_text)
    parsed_freshness_hours = int(view.freshness_hours_text)
    return parsed_margin + float(parsed_watermark) + float(parsed_freshness_hours)


@dataclass
class LegacyReplayRequestReport:
    """Totals of legacy replay requests by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_legacy_replay_request_report(
    title: str,
    items: list[LegacyReplayRequest],
    clock: Clock,
) -> LegacyReplayRequestReport:
    groups: dict[str, list[LegacyReplayRequest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyReplayRequest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_volume()), 2)
        counts[key] = len(members)
    return LegacyReplayRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LegacyReplayRequestDesk:
    """Moves legacy replay requests through their life cycle and keeps a journal of what it did."""

    store: LegacyReplayRequestStore
    validator: LegacyReplayRequestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy replay request {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyReplayRequestStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy replay request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyReplayRequestStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_legacy_replay_request_desk(store: LegacyReplayRequestStore, clock: Clock) -> LegacyReplayRequestDesk:
    return LegacyReplayRequestDesk(
        store=store,
        validator=default_legacy_replay_request_validator(),
        clock=clock,
        journal=[],
    )


def legacy_replay_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 49013.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 49013.0:
            break
        spent += amount
        accepted += 1
    return accepted


def legacy_replay_request_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.9
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def legacy_replay_request_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def probe_legacy_replay_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-replay-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
