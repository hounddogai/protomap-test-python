"""Strict notebook baselines: the record, its validation rules, stores, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictNotebookBaselineStatus(StrEnum):
    """Where a strict notebook baseline is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class StrictNotebookBaseline:
    """The record of a strict notebook baseline and its current status."""

    code: str
    name: str
    locale: str
    channel: str
    approved: bool
    created_at: int
    status: StrictNotebookBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictNotebookBaselineStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: StrictNotebookBaselineStatus) -> bool:
        match self.status:
            case StrictNotebookBaselineStatus.REQUESTED:
                match next_:
                    case StrictNotebookBaselineStatus.EXPIRED:
                        return True
                return False
            case StrictNotebookBaselineStatus.GRANTED:
                match next_:
                    case StrictNotebookBaselineStatus.EXPIRED:
                        return True
                return False
            case StrictNotebookBaselineStatus.REVOKED:
                return next_ == StrictNotebookBaselineStatus.EXPIRED
        return False

    def move_to(self, next_: StrictNotebookBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict notebook baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def measured_value(self) -> float:
        return float(self.created_at)

    def copy(self) -> StrictNotebookBaseline:
        return StrictNotebookBaseline(
            code=self.code,
            name=self.name,
            locale=self.locale,
            channel=self.channel,
            approved=self.approved,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_strict_notebook_baseline(code: str, name: str) -> StrictNotebookBaseline:
    """Starts a strict notebook baseline in status requested."""
    return StrictNotebookBaseline(
        code=code,
        name=name,
        locale="",
        channel="",
        approved=False,
        created_at=0,
        status=StrictNotebookBaselineStatus.REQUESTED,
    )


class StrictNotebookBaselineRule(Protocol):
    """A rule a strict notebook baseline must pass. Check returns its problems, or none."""

    def check(self, item: StrictNotebookBaseline) -> list[str]: ...


@dataclass
class StrictNotebookBaselineAllowedLocaleRule:
    allowed: list[str]

    def check(self, item: StrictNotebookBaseline) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.locale) in self.allowed:
            return [f"locale {item.locale} is inconsistent"]
        return []


@dataclass
class StrictNotebookBaselineCodePrefixRule:
    prefix: str

    def check(self, item: StrictNotebookBaseline) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StrictNotebookBaselineCodeLengthRule:
    max_length: int

    def check(self, item: StrictNotebookBaseline) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictNotebookBaselineRequiredChannelRule:
    message: str

    def check(self, item: StrictNotebookBaseline) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictNotebookBaselineNameLengthRule:
    max_length: int

    def check(self, item: StrictNotebookBaseline) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictNotebookBaselineRequiredNameRule:
    message: str

    def check(self, item: StrictNotebookBaseline) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictNotebookBaselineValidator:
    """Runs every rule of a strict notebook baseline."""

    rules: list[StrictNotebookBaselineRule]

    def validate(self, item: StrictNotebookBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictNotebookBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictNotebookBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_notebook_baseline_validator() -> StrictNotebookBaselineValidator:
    return StrictNotebookBaselineValidator(
        rules=[StrictNotebookBaselineAllowedLocaleRule(allowed=[]), StrictNotebookBaselineCodePrefixRule(prefix="ACM"), StrictNotebookBaselineCodeLengthRule(max_length=120), StrictNotebookBaselineRequiredChannelRule(message="strict notebook baseline needs a value"), StrictNotebookBaselineNameLengthRule(max_length=3600), StrictNotebookBaselineRequiredNameRule(message="strict notebook baseline needs an entry")],
    )


class StrictNotebookBaselineStore(Protocol):
    """Keeps strict notebook baselines by code."""

    def find(self, code: str) -> StrictNotebookBaseline | None: ...

    def save(self, item: StrictNotebookBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictNotebookBaseline]: ...


@dataclass
class MemoryStrictNotebookBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictNotebookBaseline]
    order: list[str]

    def find(self, code: str) -> StrictNotebookBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictNotebookBaseline) -> None:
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

    def list(self) -> list[StrictNotebookBaseline]:
        out: list[StrictNotebookBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_notebook_baseline_store() -> StrictNotebookBaselineStore:
    return MemoryStrictNotebookBaselineStore(items={}, order=[])


@dataclass
class CachedStrictNotebookBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictNotebookBaselineStore
    entries: dict[str, StrictNotebookBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictNotebookBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictNotebookBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictNotebookBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictNotebookBaseline]:
        return self.inner.list()


def new_cached_strict_notebook_baseline_store(
    inner: MemoryStrictNotebookBaselineStore,
    ttl: int,
    clock: Clock,
) -> StrictNotebookBaselineStore:
    return CachedStrictNotebookBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictNotebookBaselineQuery:
    """Selects strict notebook baselines. Empty fields match all."""

    locale: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictNotebookBaseline) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictNotebookBaseline]) -> list[StrictNotebookBaseline]:
        matched: list[StrictNotebookBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_notebook_baselines(
    store: StrictNotebookBaselineStore,
    query: StrictNotebookBaselineQuery,
) -> list[StrictNotebookBaseline]:
    return query.apply(store.list())


@dataclass
class StrictNotebookBaselineReport:
    """Totals of strict notebook baselines by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_strict_notebook_baseline_report(
    title: str,
    items: list[StrictNotebookBaseline],
    clock: Clock,
) -> StrictNotebookBaselineReport:
    groups: dict[str, list[StrictNotebookBaseline]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictNotebookBaseline] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return StrictNotebookBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def strict_notebook_baseline_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def classify_strict_notebook_baseline(score: float) -> str:
    """Names the band a strict notebook baseline score falls in."""
    if score < 39.6:
        return "ok"
    if score < 93.6:
        return "minimal"
    return "medium"
