"""Batched audit windows: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedAuditWindowStatus(StrEnum):
    """Where a batched audit window is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class BatchedAuditWindow:
    """One batched audit window, with what the planners need to act on it."""

    code: str
    name: str
    tags: list[str]
    owner_team: str
    batch_size: int
    sample_rate: float
    status: BatchedAuditWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedAuditWindowStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: BatchedAuditWindowStatus) -> bool:
        match self.status:
            case BatchedAuditWindowStatus.DRAFT:
                match next_:
                    case BatchedAuditWindowStatus.ACTIVE | BatchedAuditWindowStatus.SUSPENDED:
                        return True
                return False
            case BatchedAuditWindowStatus.PENDING:
                return next_ == BatchedAuditWindowStatus.SUSPENDED
            case BatchedAuditWindowStatus.ACTIVE:
                match next_:
                    case BatchedAuditWindowStatus.SUSPENDED:
                        return True
                return False
            case BatchedAuditWindowStatus.SUSPENDED:
                match next_:
                    case BatchedAuditWindowStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedAuditWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched audit window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_load(self) -> float:
        return round(float(self.batch_size) - self.sample_rate, 2)

    def copy(self) -> BatchedAuditWindow:
        return BatchedAuditWindow(
            code=self.code,
            name=self.name,
            tags=self.tags,
            owner_team=self.owner_team,
            batch_size=self.batch_size,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_batched_audit_window(code: str, name: str) -> BatchedAuditWindow:
    """Starts a batched audit window in status draft."""
    return BatchedAuditWindow(
        code=code,
        name=name,
        tags=[],
        owner_team="",
        batch_size=0,
        sample_rate=0.0,
        status=BatchedAuditWindowStatus.DRAFT,
    )


class BatchedAuditWindowRule(Protocol):
    """A rule a batched audit window must pass. Check returns its problems, or none."""

    def check(self, item: BatchedAuditWindow) -> list[str]: ...


@dataclass
class BatchedAuditWindowTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: BatchedAuditWindow) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class BatchedAuditWindowCodePrefixRule:
    prefix: str

    def check(self, item: BatchedAuditWindow) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedAuditWindowBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: BatchedAuditWindow) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedAuditWindowValidator:
    """Runs every rule of a batched audit window."""

    rules: list[BatchedAuditWindowRule]

    def validate(self, item: BatchedAuditWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedAuditWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedAuditWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_audit_window_validator() -> BatchedAuditWindowValidator:
    return BatchedAuditWindowValidator(
        rules=[BatchedAuditWindowTagsLimitRule(max_count=3600, banned=["legacy"]), BatchedAuditWindowCodePrefixRule(prefix="REF"), BatchedAuditWindowBatchSizeRangeRule(min=255, max=3600)],
    )


class BatchedAuditWindowStore(Protocol):
    """Keeps batched audit windows by code."""

    def find(self, code: str) -> BatchedAuditWindow | None: ...

    def save(self, item: BatchedAuditWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedAuditWindow]: ...


@dataclass
class MemoryBatchedAuditWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedAuditWindow]
    order: list[str]

    def find(self, code: str) -> BatchedAuditWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedAuditWindow) -> None:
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

    def list(self) -> list[BatchedAuditWindow]:
        out: list[BatchedAuditWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_audit_window_store() -> BatchedAuditWindowStore:
    return MemoryBatchedAuditWindowStore(items={}, order=[])


@dataclass
class CachedBatchedAuditWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedAuditWindowStore
    entries: dict[str, BatchedAuditWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedAuditWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedAuditWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedAuditWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedAuditWindow]:
        return self.inner.list()


def new_cached_batched_audit_window_store(
    inner: MemoryBatchedAuditWindowStore,
    ttl: int,
    clock: Clock,
) -> BatchedAuditWindowStore:
    return CachedBatchedAuditWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedAuditWindowQuery:
    """Selects batched audit windows. Empty fields match all."""

    owner_team: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedAuditWindow) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedAuditWindow]) -> list[BatchedAuditWindow]:
        matched: list[BatchedAuditWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_audit_windows(
    store: BatchedAuditWindowStore,
    query: BatchedAuditWindowQuery,
) -> list[BatchedAuditWindow]:
    return query.apply(store.list())


@dataclass
class BatchedAuditWindowView:
    """How screens and exports show a batched audit window."""

    code: str
    name: str
    owner_team: str
    batch_size: str
    sample_rate_text: str
    status_label: str


def to_batched_audit_window_view(item: BatchedAuditWindow) -> BatchedAuditWindowView:
    return BatchedAuditWindowView(
        code=item.code,
        name=item.name,
        owner_team=item.owner_team,
        batch_size=str(item.batch_size),
        sample_rate_text=format(item.sample_rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_batched_audit_window_views(items: list[BatchedAuditWindow]) -> list[BatchedAuditWindowView]:
    views: list[BatchedAuditWindowView] = []
    for item in items:
        views.append(to_batched_audit_window_view(item))
    return views


def sum_batched_audit_window_view(view: BatchedAuditWindowView) -> float:
    parsed_batch_size = int(view.batch_size)
    parsed_sample_rate = float(view.sample_rate_text)
    return float(parsed_batch_size) + parsed_sample_rate


@dataclass
class BatchedAuditWindowReport:
    """Totals of batched audit windows by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_batched_audit_window_report(
    title: str,
    items: list[BatchedAuditWindow],
    clock: Clock,
) -> BatchedAuditWindowReport:
    groups: dict[str, list[BatchedAuditWindow]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedAuditWindow] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_load()), 2)
        counts[key] = len(members)
    return BatchedAuditWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_batched_audit_window_code(code: str) -> str:
    """Puts a batched audit window code in its canonical BAW- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BAW-"):
        return clean
    return f"BAW-{clean.replace(' ', '-')}"


def batched_audit_window_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def probe_batched_audit_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-audit-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
