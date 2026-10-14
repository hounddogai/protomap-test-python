"""Snapshot claims: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SnapshotClaimStatus(StrEnum):
    """Where a snapshot claim is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class SnapshotClaim:
    """A snapshot claim as the snapshot team keeps it."""

    code: str
    title: str
    channel: str
    capacity: int
    minimum: float
    amount: float
    status: SnapshotClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SnapshotClaimStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: SnapshotClaimStatus) -> bool:
        match self.status:
            case SnapshotClaimStatus.OPEN:
                return next_ == SnapshotClaimStatus.ARCHIVED
            case SnapshotClaimStatus.IN_REVIEW:
                return next_ == SnapshotClaimStatus.REOPENED or next_ == SnapshotClaimStatus.ARCHIVED
            case SnapshotClaimStatus.RESOLVED:
                return next_ == SnapshotClaimStatus.REOPENED or next_ == SnapshotClaimStatus.ARCHIVED
            case SnapshotClaimStatus.REOPENED:
                return next_ == SnapshotClaimStatus.ARCHIVED
        return False

    def move_to(self, next_: SnapshotClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"snapshot claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def adjusted_value(self) -> float:
        return round(self.minimum + float(self.capacity), 2)

    def copy(self) -> SnapshotClaim:
        return SnapshotClaim(
            code=self.code,
            title=self.title,
            channel=self.channel,
            capacity=self.capacity,
            minimum=self.minimum,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_snapshot_claim(code: str, title: str) -> SnapshotClaim:
    """Starts a snapshot claim in status open."""
    return SnapshotClaim(
        code=code,
        title=title,
        channel="",
        capacity=0,
        minimum=0.0,
        amount=0.0,
        status=SnapshotClaimStatus.OPEN,
    )


class SnapshotClaimRule(Protocol):
    """A rule a snapshot claim must pass. Check returns its problems, or none."""

    def check(self, item: SnapshotClaim) -> list[str]: ...


@dataclass
class SnapshotClaimAmountRangeRule:
    min: float
    max: float

    def check(self, item: SnapshotClaim) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class SnapshotClaimRequiredTitleRule:
    message: str

    def check(self, item: SnapshotClaim) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class SnapshotClaimRequiredChannelRule:
    message: str

    def check(self, item: SnapshotClaim) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class SnapshotClaimCodeLengthRule:
    max_length: int

    def check(self, item: SnapshotClaim) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SnapshotClaimValidator:
    """Runs every rule of a snapshot claim."""

    rules: list[SnapshotClaimRule]

    def validate(self, item: SnapshotClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SnapshotClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SnapshotClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_snapshot_claim_validator() -> SnapshotClaimValidator:
    return SnapshotClaimValidator(
        rules=[SnapshotClaimAmountRangeRule(min=2.6, max=2827.6), SnapshotClaimRequiredTitleRule(message="snapshot claim needs this field"), SnapshotClaimRequiredChannelRule(message="snapshot claim needs an entry"), SnapshotClaimCodeLengthRule(max_length=86400)],
    )


class SnapshotClaimStore(Protocol):
    """Keeps snapshot claims by code."""

    def find(self, code: str) -> SnapshotClaim | None: ...

    def save(self, item: SnapshotClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SnapshotClaim]: ...


@dataclass
class MemorySnapshotClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SnapshotClaim]
    order: list[str]

    def find(self, code: str) -> SnapshotClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SnapshotClaim) -> None:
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

    def list(self) -> list[SnapshotClaim]:
        out: list[SnapshotClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_snapshot_claim_store() -> SnapshotClaimStore:
    return MemorySnapshotClaimStore(items={}, order=[])


@dataclass
class CachedSnapshotClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySnapshotClaimStore
    entries: dict[str, SnapshotClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SnapshotClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SnapshotClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SnapshotClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SnapshotClaim]:
        return self.inner.list()


def new_cached_snapshot_claim_store(inner: MemorySnapshotClaimStore, ttl: int, clock: Clock) -> SnapshotClaimStore:
    return CachedSnapshotClaimStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SnapshotClaimQuery:
    """Selects snapshot claims. Empty fields match all."""

    channel: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: SnapshotClaim) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SnapshotClaim]) -> list[SnapshotClaim]:
        matched: list[SnapshotClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_snapshot_claims(store: SnapshotClaimStore, query: SnapshotClaimQuery) -> list[SnapshotClaim]:
    return query.apply(store.list())


@dataclass
class SnapshotClaimView:
    """How screens and exports show a snapshot claim."""

    code: str
    title: str
    channel: str
    capacity: str
    minimum: str
    amount: str
    status_label: str


def to_snapshot_claim_view(item: SnapshotClaim) -> SnapshotClaimView:
    return SnapshotClaimView(
        code=item.code,
        title=item.title,
        channel=item.channel,
        capacity=str(item.capacity),
        minimum=format(item.minimum, ".2f"),
        amount=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_snapshot_claim_views(items: list[SnapshotClaim]) -> list[SnapshotClaimView]:
    views: list[SnapshotClaimView] = []
    for item in items:
        views.append(to_snapshot_claim_view(item))
    return views


def sum_snapshot_claim_view(view: SnapshotClaimView) -> float:
    parsed_capacity = int(view.capacity)
    parsed_minimum = float(view.minimum)
    parsed_amount = float(view.amount)
    return float(parsed_capacity) + parsed_minimum + parsed_amount


@dataclass
class SnapshotClaimReport:
    """Totals of snapshot claims by channel."""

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


def build_snapshot_claim_report(title: str, items: list[SnapshotClaim], clock: Clock) -> SnapshotClaimReport:
    groups: dict[str, list[SnapshotClaim]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SnapshotClaim] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_value()), 2)
        counts[key] = len(members)
    return SnapshotClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SnapshotClaimService:
    """Moves snapshot claims through their life cycle and keeps a journal of what it did."""

    store: SnapshotClaimStore
    validator: SnapshotClaimValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"snapshot claim {code} not found")
        self.validator.require_valid(item)
        item.move_to(SnapshotClaimStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"snapshot claim {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SnapshotClaimStatus.ARCHIVED)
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


def new_snapshot_claim_service(store: SnapshotClaimStore, clock: Clock) -> SnapshotClaimService:
    return SnapshotClaimService(store=store, validator=default_snapshot_claim_validator(), clock=clock, journal=[])


def probe_snapshot_claim() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("snapshot-claim")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_snapshot_claim_code(code: str) -> str:
    """Puts a snapshot claim code in its canonical SC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SC-"):
        return clean
    return f"SC-{clean.replace(' ', '-')}"


def classify_snapshot_claim(score: float) -> str:
    """Names the band a snapshot claim score falls in."""
    if score < 29.7:
        return "high"
    if score < 31.7:
        return "minimal"
    if score < 40.5:
        return "critical"
    if score < 74.2:
        return "low"
    return "watch"
