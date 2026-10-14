"""Default notebook bundles: the record, its validation rules, stores, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultNotebookBundleStatus(StrEnum):
    """Where a default notebook bundle is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DefaultNotebookBundle:
    """One default notebook bundle, with what the planners need to act on it."""

    code: str
    title: str
    label: str
    pinned: bool
    active: bool
    expires_at: int
    limit: int
    status: DefaultNotebookBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultNotebookBundleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultNotebookBundleStatus) -> bool:
        match self.status:
            case DefaultNotebookBundleStatus.REQUESTED:
                match next_:
                    case DefaultNotebookBundleStatus.EXPIRED:
                        return True
                return False
            case DefaultNotebookBundleStatus.GRANTED:
                match next_:
                    case DefaultNotebookBundleStatus.REVOKED:
                        return True
                return False
            case DefaultNotebookBundleStatus.REVOKED:
                match next_:
                    case DefaultNotebookBundleStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultNotebookBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default notebook bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{'default notebook bundle'} {self.code}"

    def weighted_value(self) -> float:
        return round(float(self.expires_at) - float(self.limit), 2)

    def copy(self) -> DefaultNotebookBundle:
        return DefaultNotebookBundle(
            code=self.code,
            title=self.title,
            label=self.label,
            pinned=self.pinned,
            active=self.active,
            expires_at=self.expires_at,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_default_notebook_bundle(code: str, title: str) -> DefaultNotebookBundle:
    """Starts a default notebook bundle in status requested."""
    return DefaultNotebookBundle(
        code=code,
        title=title,
        label="",
        pinned=False,
        active=False,
        expires_at=0,
        limit=0,
        status=DefaultNotebookBundleStatus.REQUESTED,
    )


class DefaultNotebookBundleRule(Protocol):
    """A rule a default notebook bundle must pass. Check returns its problems, or none."""

    def check(self, item: DefaultNotebookBundle) -> list[str]: ...


@dataclass
class DefaultNotebookBundleAllowedCodeRule:
    allowed: list[str]

    def check(self, item: DefaultNotebookBundle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is out of range"]
        return []


@dataclass
class DefaultNotebookBundleRequiredCodeRule:
    message: str

    def check(self, item: DefaultNotebookBundle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultNotebookBundleCodeLengthRule:
    max_length: int

    def check(self, item: DefaultNotebookBundle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultNotebookBundleLabelLengthRule:
    max_length: int

    def check(self, item: DefaultNotebookBundle) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultNotebookBundleRequiredLabelRule:
    message: str

    def check(self, item: DefaultNotebookBundle) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultNotebookBundlePinnedGuardRule:
    limit: int

    def check(self, item: DefaultNotebookBundle) -> list[str]:
        if item.pinned and item.expires_at > self.limit:
            return [f"expires at {item.expires_at} exceeds {self.limit} while pinned"]
        return []


@dataclass
class DefaultNotebookBundleValidator:
    """Runs every rule of a default notebook bundle."""

    rules: list[DefaultNotebookBundleRule]

    def validate(self, item: DefaultNotebookBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultNotebookBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultNotebookBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_notebook_bundle_validator() -> DefaultNotebookBundleValidator:
    return DefaultNotebookBundleValidator(
        rules=[DefaultNotebookBundleAllowedCodeRule(allowed=["default"]), DefaultNotebookBundleRequiredCodeRule(message="default notebook bundle needs an entry"), DefaultNotebookBundleCodeLengthRule(max_length=255), DefaultNotebookBundleLabelLengthRule(max_length=32), DefaultNotebookBundleRequiredLabelRule(message="default notebook bundle needs this field"), DefaultNotebookBundlePinnedGuardRule(limit=86400)],
    )


class DefaultNotebookBundleStore(Protocol):
    """Keeps default notebook bundles by code."""

    def find(self, code: str) -> DefaultNotebookBundle | None: ...

    def save(self, item: DefaultNotebookBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultNotebookBundle]: ...


@dataclass
class MemoryDefaultNotebookBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultNotebookBundle]
    order: list[str]

    def find(self, code: str) -> DefaultNotebookBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultNotebookBundle) -> None:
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

    def list(self) -> list[DefaultNotebookBundle]:
        out: list[DefaultNotebookBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_notebook_bundle_store() -> DefaultNotebookBundleStore:
    return MemoryDefaultNotebookBundleStore(items={}, order=[])


@dataclass
class CachedDefaultNotebookBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultNotebookBundleStore
    entries: dict[str, DefaultNotebookBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultNotebookBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultNotebookBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultNotebookBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultNotebookBundle]:
        return self.inner.list()


def new_cached_default_notebook_bundle_store(
    inner: MemoryDefaultNotebookBundleStore,
    ttl: int,
    clock: Clock,
) -> DefaultNotebookBundleStore:
    return CachedDefaultNotebookBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultNotebookBundleQuery:
    """Selects default notebook bundles. Empty fields match all."""

    title: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultNotebookBundle) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultNotebookBundle]) -> list[DefaultNotebookBundle]:
        matched: list[DefaultNotebookBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_notebook_bundles(
    store: DefaultNotebookBundleStore,
    query: DefaultNotebookBundleQuery,
) -> list[DefaultNotebookBundle]:
    return query.apply(store.list())


@dataclass
class DefaultNotebookBundleReport:
    """Totals of default notebook bundles by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_default_notebook_bundle_report(
    title: str,
    items: list[DefaultNotebookBundle],
    clock: Clock,
) -> DefaultNotebookBundleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_value()
        counts[key] = counts.get(key, 0) + 1
    return DefaultNotebookBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def default_notebook_bundle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 34192.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 34192.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_default_notebook_bundle(score: float) -> str:
    """Names the band a default notebook bundle score falls in."""
    if score < 39.6:
        return "critical"
    if score < 43.9:
        return "watch"
    if score < 47.5:
        return "medium"
    return "ok"


def default_notebook_bundle_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
