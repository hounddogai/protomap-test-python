"""Lenient retention requests: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientRetentionRequestStatus(StrEnum):
    """Where a lenient retention request is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class LenientRetentionRequest:
    """One lenient retention request, with what the planners need to act on it."""

    code: str
    label: str
    duration_minutes: int
    sequence: int
    bytes_scanned: int
    region: str
    owner_team: str
    maximum: float
    drift: float
    status: LenientRetentionRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientRetentionRequestStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: LenientRetentionRequestStatus) -> bool:
        match self.status:
            case LenientRetentionRequestStatus.REQUESTED:
                match next_:
                    case LenientRetentionRequestStatus.REVOKED:
                        return True
                return False
            case LenientRetentionRequestStatus.GRANTED:
                match next_:
                    case LenientRetentionRequestStatus.REVOKED | LenientRetentionRequestStatus.EXPIRED:
                        return True
                return False
            case LenientRetentionRequestStatus.REVOKED:
                return next_ == LenientRetentionRequestStatus.EXPIRED
        return False

    def move_to(self, next_: LenientRetentionRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient retention request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def projected_exposure(self) -> float:
        return round(float(self.bytes_scanned) - self.maximum, 2)

    def copy(self) -> LenientRetentionRequest:
        return LenientRetentionRequest(
            code=self.code,
            label=self.label,
            duration_minutes=self.duration_minutes,
            sequence=self.sequence,
            bytes_scanned=self.bytes_scanned,
            region=self.region,
            owner_team=self.owner_team,
            maximum=self.maximum,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_lenient_retention_request(code: str, label: str) -> LenientRetentionRequest:
    """Starts a lenient retention request in status requested."""
    return LenientRetentionRequest(
        code=code,
        label=label,
        duration_minutes=0,
        sequence=0,
        bytes_scanned=0,
        region="",
        owner_team="",
        maximum=0.0,
        drift=0.0,
        status=LenientRetentionRequestStatus.REQUESTED,
    )


class LenientRetentionRequestRule(Protocol):
    """A rule a lenient retention request must pass. Check returns its problems, or none."""

    def check(self, item: LenientRetentionRequest) -> list[str]: ...


@dataclass
class LenientRetentionRequestMaximumRangeRule:
    min: float
    max: float

    def check(self, item: LenientRetentionRequest) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class LenientRetentionRequestAllowedCodeRule:
    allowed: list[str]

    def check(self, item: LenientRetentionRequest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is duplicated"]
        return []


@dataclass
class LenientRetentionRequestRequiredCodeRule:
    message: str

    def check(self, item: LenientRetentionRequest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientRetentionRequestValidator:
    """Runs every rule of a lenient retention request."""

    rules: list[LenientRetentionRequestRule]

    def validate(self, item: LenientRetentionRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientRetentionRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientRetentionRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_retention_request_validator() -> LenientRetentionRequestValidator:
    return LenientRetentionRequestValidator(
        rules=[LenientRetentionRequestMaximumRangeRule(min=10.0, max=2978.3), LenientRetentionRequestAllowedCodeRule(allowed=["strict", "tiered"]), LenientRetentionRequestRequiredCodeRule(message="lenient retention request needs this field")],
    )


class LenientRetentionRequestStore(Protocol):
    """Keeps lenient retention requests by code."""

    def find(self, code: str) -> LenientRetentionRequest | None: ...

    def save(self, item: LenientRetentionRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientRetentionRequest]: ...


@dataclass
class MemoryLenientRetentionRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientRetentionRequest]
    order: list[str]

    def find(self, code: str) -> LenientRetentionRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientRetentionRequest) -> None:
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

    def list(self) -> list[LenientRetentionRequest]:
        out: list[LenientRetentionRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_retention_request_store() -> LenientRetentionRequestStore:
    return MemoryLenientRetentionRequestStore(items={}, order=[])


@dataclass
class CachedLenientRetentionRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientRetentionRequestStore
    entries: dict[str, LenientRetentionRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientRetentionRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientRetentionRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientRetentionRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientRetentionRequest]:
        return self.inner.list()


def new_cached_lenient_retention_request_store(
    inner: MemoryLenientRetentionRequestStore,
    ttl: int,
    clock: Clock,
) -> LenientRetentionRequestStore:
    return CachedLenientRetentionRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientRetentionRequestQuery:
    """Selects lenient retention requests. Empty fields match all."""

    region: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientRetentionRequest) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientRetentionRequest]) -> list[LenientRetentionRequest]:
        matched: list[LenientRetentionRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_retention_requests(
    store: LenientRetentionRequestStore,
    query: LenientRetentionRequestQuery,
) -> list[LenientRetentionRequest]:
    return query.apply(store.list())


@dataclass
class LenientRetentionRequestView:
    """How screens and exports show a lenient retention request."""

    code: str
    label: str
    duration_minutes: str
    sequence_text: str
    bytes_scanned: str
    region: str
    owner_team: str
    maximum_text: str
    drift: str
    status_label: str


def to_lenient_retention_request_view(item: LenientRetentionRequest) -> LenientRetentionRequestView:
    return LenientRetentionRequestView(
        code=item.code,
        label=item.label,
        duration_minutes=str(item.duration_minutes),
        sequence_text=str(item.sequence),
        bytes_scanned=str(item.bytes_scanned),
        region=item.region,
        owner_team=item.owner_team,
        maximum_text=format(item.maximum, ".2f"),
        drift=format(item.drift, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_retention_request_views(items: list[LenientRetentionRequest]) -> list[LenientRetentionRequestView]:
    views: list[LenientRetentionRequestView] = []
    for item in items:
        views.append(to_lenient_retention_request_view(item))
    return views


def sum_lenient_retention_request_view(view: LenientRetentionRequestView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_sequence = int(view.sequence_text)
    parsed_bytes_scanned = int(view.bytes_scanned)
    return float(parsed_duration_minutes) + float(parsed_sequence) + float(parsed_bytes_scanned)


@dataclass
class LenientRetentionRequestReport:
    """Totals of lenient retention requests by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_lenient_retention_request_report(
    title: str,
    items: list[LenientRetentionRequest],
    clock: Clock,
) -> LenientRetentionRequestReport:
    groups: dict[str, list[LenientRetentionRequest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientRetentionRequest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return LenientRetentionRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientRetentionRequestDesk:
    """Moves lenient retention requests through their life cycle and keeps a journal of what it did."""

    store: LenientRetentionRequestStore
    validator: LenientRetentionRequestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient retention request {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientRetentionRequestStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient retention request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientRetentionRequestStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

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


def new_lenient_retention_request_desk(
    store: LenientRetentionRequestStore,
    clock: Clock,
) -> LenientRetentionRequestDesk:
    return LenientRetentionRequestDesk(
        store=store,
        validator=default_lenient_retention_request_validator(),
        clock=clock,
        journal=[],
    )


def lenient_retention_request_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.13
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_lenient_retention_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-retention-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_lenient_retention_request_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def lenient_retention_request_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600
