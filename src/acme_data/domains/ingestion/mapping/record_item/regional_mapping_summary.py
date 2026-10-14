"""Regional mapping summaries: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RegionalMappingSummaryStatus(StrEnum):
    """Where a regional mapping summary is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RegionalMappingSummary:
    """A regional mapping summary as the mapping team keeps it."""

    code: str
    title: str
    dataset_id: str
    cost: float
    starts_at: int
    checksum: str
    limit: int
    capacity: int
    owner_team: str
    row_count: int
    status: RegionalMappingSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalMappingSummaryStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RegionalMappingSummaryStatus) -> bool:
        match self.status:
            case RegionalMappingSummaryStatus.DRAFT:
                match next_:
                    case RegionalMappingSummaryStatus.PENDING | RegionalMappingSummaryStatus.CLOSED:
                        return True
                return False
            case RegionalMappingSummaryStatus.PENDING:
                return next_ == RegionalMappingSummaryStatus.ACTIVE or next_ == RegionalMappingSummaryStatus.SUSPENDED
            case RegionalMappingSummaryStatus.ACTIVE:
                match next_:
                    case RegionalMappingSummaryStatus.SUSPENDED:
                        return True
                return False
            case RegionalMappingSummaryStatus.SUSPENDED:
                match next_:
                    case RegionalMappingSummaryStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalMappingSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional mapping summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'regional mapping summary'} {self.code}"

    def projected_load(self) -> float:
        return round(self.cost - float(self.limit), 2)

    def copy(self) -> RegionalMappingSummary:
        return RegionalMappingSummary(
            code=self.code,
            title=self.title,
            dataset_id=self.dataset_id,
            cost=self.cost,
            starts_at=self.starts_at,
            checksum=self.checksum,
            limit=self.limit,
            capacity=self.capacity,
            owner_team=self.owner_team,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_regional_mapping_summary(code: str, title: str) -> RegionalMappingSummary:
    """Starts a regional mapping summary in status draft."""
    return RegionalMappingSummary(
        code=code,
        title=title,
        dataset_id="",
        cost=0.0,
        starts_at=0,
        checksum="",
        limit=0,
        capacity=0,
        owner_team="",
        row_count=0,
        status=RegionalMappingSummaryStatus.DRAFT,
    )


class RegionalMappingSummaryRule(Protocol):
    """A rule a regional mapping summary must pass. Check returns its problems, or none."""

    def check(self, item: RegionalMappingSummary) -> list[str]: ...


@dataclass
class RegionalMappingSummaryAllowedOwnerTeamRule:
    allowed: list[str]

    def check(self, item: RegionalMappingSummary) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_team) in self.allowed:
            return [f"owner team {item.owner_team} is blocked"]
        return []


@dataclass
class RegionalMappingSummaryLimitRangeRule:
    min: int
    max: int

    def check(self, item: RegionalMappingSummary) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class RegionalMappingSummaryTitleLengthRule:
    max_length: int

    def check(self, item: RegionalMappingSummary) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalMappingSummaryDatasetIdLengthRule:
    max_length: int

    def check(self, item: RegionalMappingSummary) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalMappingSummaryValidator:
    """Runs every rule of a regional mapping summary."""

    rules: list[RegionalMappingSummaryRule]

    def validate(self, item: RegionalMappingSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalMappingSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalMappingSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_mapping_summary_validator() -> RegionalMappingSummaryValidator:
    return RegionalMappingSummaryValidator(
        rules=[RegionalMappingSummaryAllowedOwnerTeamRule(allowed=["pending"]), RegionalMappingSummaryLimitRangeRule(min=16, max=32), RegionalMappingSummaryTitleLengthRule(max_length=120), RegionalMappingSummaryDatasetIdLengthRule(max_length=32)],
    )


class RegionalMappingSummaryStore(Protocol):
    """Keeps regional mapping summaries by code."""

    def find(self, code: str) -> RegionalMappingSummary | None: ...

    def save(self, item: RegionalMappingSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalMappingSummary]: ...


@dataclass
class MemoryRegionalMappingSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalMappingSummary]
    order: list[str]

    def find(self, code: str) -> RegionalMappingSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalMappingSummary) -> None:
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

    def list(self) -> list[RegionalMappingSummary]:
        out: list[RegionalMappingSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_mapping_summary_store() -> RegionalMappingSummaryStore:
    return MemoryRegionalMappingSummaryStore(items={}, order=[])


@dataclass
class CachedRegionalMappingSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalMappingSummaryStore
    entries: dict[str, RegionalMappingSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalMappingSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalMappingSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalMappingSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalMappingSummary]:
        return self.inner.list()


def new_cached_regional_mapping_summary_store(
    inner: MemoryRegionalMappingSummaryStore,
    ttl: int,
    clock: Clock,
) -> RegionalMappingSummaryStore:
    return CachedRegionalMappingSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalMappingSummaryQuery:
    """Selects regional mapping summaries. Empty fields match all."""

    owner_team: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalMappingSummary) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalMappingSummary]) -> list[RegionalMappingSummary]:
        matched: list[RegionalMappingSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_mapping_summaries(
    store: RegionalMappingSummaryStore,
    query: RegionalMappingSummaryQuery,
) -> list[RegionalMappingSummary]:
    return query.apply(store.list())


@dataclass
class RegionalMappingSummaryReport:
    """Totals of regional mapping summaries by owner team."""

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


def build_regional_mapping_summary_report(
    title: str,
    items: list[RegionalMappingSummary],
    clock: Clock,
) -> RegionalMappingSummaryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return RegionalMappingSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalMappingSummaryManager:
    """Moves regional mapping summaries through their life cycle and keeps a journal of what it did."""

    store: RegionalMappingSummaryStore
    validator: RegionalMappingSummaryValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional mapping summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalMappingSummaryStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional mapping summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalMappingSummaryStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_regional_mapping_summary_manager(
    store: RegionalMappingSummaryStore,
    clock: Clock,
) -> RegionalMappingSummaryManager:
    return RegionalMappingSummaryManager(
        store=store,
        validator=default_regional_mapping_summary_validator(),
        clock=clock,
        journal=[],
    )


def regional_mapping_summary_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def probe_regional_mapping_summary() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-mapping-summary")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_regional_mapping_summary_code(code: str) -> str:
    """Puts a regional mapping summary code in its canonical RMS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RMS-"):
        return clean
    return f"RMS-{clean.replace(' ', '-')}"


def regional_mapping_summary_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 54318.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 54318.0:
            break
        spent += amount
        accepted += 1
    return accepted
