"""Regional tag policy windows: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RegionalTagPolicyWindowStatus(StrEnum):
    """Where a regional tag policy window is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RegionalTagPolicyWindow:
    """The record of a regional tag policy window and its current status."""

    code: str
    label: str
    freshness_hours: int
    notes: str
    starts_at: int
    minimum: float
    status: RegionalTagPolicyWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalTagPolicyWindowStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalTagPolicyWindowStatus) -> bool:
        match self.status:
            case RegionalTagPolicyWindowStatus.REQUESTED:
                return next_ == RegionalTagPolicyWindowStatus.REVOKED or next_ == RegionalTagPolicyWindowStatus.EXPIRED
            case RegionalTagPolicyWindowStatus.GRANTED:
                return next_ == RegionalTagPolicyWindowStatus.REVOKED or next_ == RegionalTagPolicyWindowStatus.EXPIRED
            case RegionalTagPolicyWindowStatus.REVOKED:
                return next_ == RegionalTagPolicyWindowStatus.EXPIRED
        return False

    def move_to(self, next_: RegionalTagPolicyWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional tag policy window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{'regional tag policy window'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(self.minimum * float(self.freshness_hours), 2)

    def copy(self) -> RegionalTagPolicyWindow:
        return RegionalTagPolicyWindow(
            code=self.code,
            label=self.label,
            freshness_hours=self.freshness_hours,
            notes=self.notes,
            starts_at=self.starts_at,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_regional_tag_policy_window(code: str, label: str) -> RegionalTagPolicyWindow:
    """Starts a regional tag policy window in status requested."""
    return RegionalTagPolicyWindow(
        code=code,
        label=label,
        freshness_hours=0,
        notes="",
        starts_at=0,
        minimum=0.0,
        status=RegionalTagPolicyWindowStatus.REQUESTED,
    )


class RegionalTagPolicyWindowRule(Protocol):
    """A rule a regional tag policy window must pass. Check returns its problems, or none."""

    def check(self, item: RegionalTagPolicyWindow) -> list[str]: ...


@dataclass
class RegionalTagPolicyWindowRequiredLabelRule:
    message: str

    def check(self, item: RegionalTagPolicyWindow) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalTagPolicyWindowRequiredCodeRule:
    message: str

    def check(self, item: RegionalTagPolicyWindow) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalTagPolicyWindowNotesLengthRule:
    max_length: int

    def check(self, item: RegionalTagPolicyWindow) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalTagPolicyWindowValidator:
    """Runs every rule of a regional tag policy window."""

    rules: list[RegionalTagPolicyWindowRule]

    def validate(self, item: RegionalTagPolicyWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalTagPolicyWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalTagPolicyWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_tag_policy_window_validator() -> RegionalTagPolicyWindowValidator:
    return RegionalTagPolicyWindowValidator(
        rules=[RegionalTagPolicyWindowRequiredLabelRule(message="regional tag policy window needs this field"), RegionalTagPolicyWindowRequiredCodeRule(message="regional tag policy window needs a value"), RegionalTagPolicyWindowNotesLengthRule(max_length=120)],
    )


class RegionalTagPolicyWindowStore(Protocol):
    """Keeps regional tag policy windows by code."""

    def find(self, code: str) -> RegionalTagPolicyWindow | None: ...

    def save(self, item: RegionalTagPolicyWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalTagPolicyWindow]: ...


@dataclass
class MemoryRegionalTagPolicyWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalTagPolicyWindow]
    order: list[str]

    def find(self, code: str) -> RegionalTagPolicyWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalTagPolicyWindow) -> None:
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

    def list(self) -> list[RegionalTagPolicyWindow]:
        out: list[RegionalTagPolicyWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_tag_policy_window_store() -> RegionalTagPolicyWindowStore:
    return MemoryRegionalTagPolicyWindowStore(items={}, order=[])


@dataclass
class CachedRegionalTagPolicyWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalTagPolicyWindowStore
    entries: dict[str, RegionalTagPolicyWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalTagPolicyWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalTagPolicyWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalTagPolicyWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalTagPolicyWindow]:
        return self.inner.list()


def new_cached_regional_tag_policy_window_store(
    inner: MemoryRegionalTagPolicyWindowStore,
    ttl: int,
    clock: Clock,
) -> RegionalTagPolicyWindowStore:
    return CachedRegionalTagPolicyWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalTagPolicyWindowQuery:
    """Selects regional tag policy windows. Empty fields match all."""

    label: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalTagPolicyWindow) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalTagPolicyWindow]) -> list[RegionalTagPolicyWindow]:
        matched: list[RegionalTagPolicyWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_tag_policy_windows(
    store: RegionalTagPolicyWindowStore,
    query: RegionalTagPolicyWindowQuery,
) -> list[RegionalTagPolicyWindow]:
    return query.apply(store.list())


@dataclass
class RegionalTagPolicyWindowReport:
    """Totals of regional tag policy windows by label."""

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


def build_regional_tag_policy_window_report(
    title: str,
    items: list[RegionalTagPolicyWindow],
    clock: Clock,
) -> RegionalTagPolicyWindowReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_volume()
        counts[key] = counts.get(key, 0) + 1
    return RegionalTagPolicyWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalTagPolicyWindowDesk:
    """Moves regional tag policy windows through their life cycle and keeps a journal of what it did."""

    store: RegionalTagPolicyWindowStore
    validator: RegionalTagPolicyWindowValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional tag policy window {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalTagPolicyWindowStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional tag policy window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalTagPolicyWindowStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_regional_tag_policy_window_desk(
    store: RegionalTagPolicyWindowStore,
    clock: Clock,
) -> RegionalTagPolicyWindowDesk:
    return RegionalTagPolicyWindowDesk(
        store=store,
        validator=default_regional_tag_policy_window_validator(),
        clock=clock,
        journal=[],
    )


def regional_tag_policy_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.64
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_regional_tag_policy_window(score: float) -> str:
    """Names the band a regional tag policy window score falls in."""
    if score < 65.3:
        return "elevated"
    if score < 78.4:
        return "watch"
    return "low"


def probe_regional_tag_policy_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-tag-policy-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
