"""Pending feature view overrides: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingFeatureViewOverrideStatus(StrEnum):
    """Where a pending feature view override is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PendingFeatureViewOverride:
    """One pending feature view override, with what the planners need to act on it."""

    code: str
    name: str
    drift: float
    visible: bool
    channel: str
    status: PendingFeatureViewOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingFeatureViewOverrideStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PendingFeatureViewOverrideStatus) -> bool:
        match self.status:
            case PendingFeatureViewOverrideStatus.PLANNED:
                match next_:
                    case PendingFeatureViewOverrideStatus.IN_PROGRESS | PendingFeatureViewOverrideStatus.CANCELLED:
                        return True
                return False
            case PendingFeatureViewOverrideStatus.SCHEDULED:
                match next_:
                    case PendingFeatureViewOverrideStatus.IN_PROGRESS | PendingFeatureViewOverrideStatus.COMPLETED:
                        return True
                return False
            case PendingFeatureViewOverrideStatus.IN_PROGRESS:
                match next_:
                    case PendingFeatureViewOverrideStatus.COMPLETED | PendingFeatureViewOverrideStatus.CANCELLED:
                        return True
                return False
            case PendingFeatureViewOverrideStatus.COMPLETED:
                match next_:
                    case PendingFeatureViewOverrideStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingFeatureViewOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending feature view override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'pending feature view override'} {self.code}"

    def measured_value(self) -> float:
        return self.drift

    def copy(self) -> PendingFeatureViewOverride:
        return PendingFeatureViewOverride(
            code=self.code,
            name=self.name,
            drift=self.drift,
            visible=self.visible,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_pending_feature_view_override(code: str, name: str) -> PendingFeatureViewOverride:
    """Starts a pending feature view override in status planned."""
    return PendingFeatureViewOverride(
        code=code,
        name=name,
        drift=0.0,
        visible=False,
        channel="",
        status=PendingFeatureViewOverrideStatus.PLANNED,
    )


class PendingFeatureViewOverrideRule(Protocol):
    """A rule a pending feature view override must pass. Check returns its problems, or none."""

    def check(self, item: PendingFeatureViewOverride) -> list[str]: ...


@dataclass
class PendingFeatureViewOverrideCodePrefixRule:
    prefix: str

    def check(self, item: PendingFeatureViewOverride) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingFeatureViewOverrideDriftRangeRule:
    min: float
    max: float

    def check(self, item: PendingFeatureViewOverride) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingFeatureViewOverrideVisibleGuardRule:
    limit: float

    def check(self, item: PendingFeatureViewOverride) -> list[str]:
        if item.visible and item.drift > self.limit:
            return [f"drift {item.drift} exceeds {self.limit} while visible"]
        return []


@dataclass
class PendingFeatureViewOverrideAllowedNameRule:
    allowed: list[str]

    def check(self, item: PendingFeatureViewOverride) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is unknown"]
        return []


@dataclass
class PendingFeatureViewOverrideNameLengthRule:
    max_length: int

    def check(self, item: PendingFeatureViewOverride) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingFeatureViewOverrideValidator:
    """Runs every rule of a pending feature view override."""

    rules: list[PendingFeatureViewOverrideRule]

    def validate(self, item: PendingFeatureViewOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingFeatureViewOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingFeatureViewOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_feature_view_override_validator() -> PendingFeatureViewOverrideValidator:
    return PendingFeatureViewOverrideValidator(
        rules=[PendingFeatureViewOverrideCodePrefixRule(prefix="ACM"), PendingFeatureViewOverrideDriftRangeRule(min=2.5, max=1953.4), PendingFeatureViewOverrideVisibleGuardRule(limit=7.9), PendingFeatureViewOverrideAllowedNameRule(allowed=["strict", "weighted", "lenient"]), PendingFeatureViewOverrideNameLengthRule(max_length=86400)],
    )


class PendingFeatureViewOverrideStore(Protocol):
    """Keeps pending feature view overrides by code."""

    def find(self, code: str) -> PendingFeatureViewOverride | None: ...

    def save(self, item: PendingFeatureViewOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingFeatureViewOverride]: ...


@dataclass
class MemoryPendingFeatureViewOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingFeatureViewOverride]
    order: list[str]

    def find(self, code: str) -> PendingFeatureViewOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingFeatureViewOverride) -> None:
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

    def list(self) -> list[PendingFeatureViewOverride]:
        out: list[PendingFeatureViewOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_feature_view_override_store() -> PendingFeatureViewOverrideStore:
    return MemoryPendingFeatureViewOverrideStore(items={}, order=[])


@dataclass
class CachedPendingFeatureViewOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingFeatureViewOverrideStore
    entries: dict[str, PendingFeatureViewOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingFeatureViewOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingFeatureViewOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingFeatureViewOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingFeatureViewOverride]:
        return self.inner.list()


def new_cached_pending_feature_view_override_store(
    inner: MemoryPendingFeatureViewOverrideStore,
    ttl: int,
    clock: Clock,
) -> PendingFeatureViewOverrideStore:
    return CachedPendingFeatureViewOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingFeatureViewOverrideQuery:
    """Selects pending feature view overrides. Empty fields match all."""

    channel: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingFeatureViewOverride) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingFeatureViewOverride]) -> list[PendingFeatureViewOverride]:
        matched: list[PendingFeatureViewOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_feature_view_overrides(
    store: PendingFeatureViewOverrideStore,
    query: PendingFeatureViewOverrideQuery,
) -> list[PendingFeatureViewOverride]:
    return query.apply(store.list())


@dataclass
class PendingFeatureViewOverrideReport:
    """Totals of pending feature view overrides by channel."""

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


def build_pending_feature_view_override_report(
    title: str,
    items: list[PendingFeatureViewOverride],
    clock: Clock,
) -> PendingFeatureViewOverrideReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return PendingFeatureViewOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PendingFeatureViewOverrideDesk:
    """Moves pending feature view overrides through their life cycle and keeps a journal of what it did."""

    store: PendingFeatureViewOverrideStore
    validator: PendingFeatureViewOverrideValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending feature view override {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingFeatureViewOverrideStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending feature view override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingFeatureViewOverrideStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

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


def new_pending_feature_view_override_desk(
    store: PendingFeatureViewOverrideStore,
    clock: Clock,
) -> PendingFeatureViewOverrideDesk:
    return PendingFeatureViewOverrideDesk(
        store=store,
        validator=default_pending_feature_view_override_validator(),
        clock=clock,
        journal=[],
    )


def normalize_pending_feature_view_override_code(code: str) -> str:
    """Puts a pending feature view override code in its canonical PFVO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PFVO-"):
        return clean
    return f"PFVO-{clean.replace(' ', '-')}"


def probe_pending_feature_view_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-feature-view-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def pending_feature_view_override_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600
