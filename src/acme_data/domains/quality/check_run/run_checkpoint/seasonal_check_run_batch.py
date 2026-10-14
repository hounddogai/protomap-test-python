"""Seasonal check run batches: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalCheckRunBatchStatus(StrEnum):
    """Where a seasonal check run batch is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class SeasonalCheckRunBatch:
    """A seasonal check run batch. Its code is unique within a tenant."""

    code: str
    name: str
    bytes_scanned: int
    created_at: int
    owner_team: str
    unit: str
    grace_days: int
    attributes: dict[str, str]
    watermark: int
    status: SeasonalCheckRunBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalCheckRunBatchStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: SeasonalCheckRunBatchStatus) -> bool:
        match self.status:
            case SeasonalCheckRunBatchStatus.PROPOSED:
                match next_:
                    case SeasonalCheckRunBatchStatus.APPROVED | SeasonalCheckRunBatchStatus.REJECTED:
                        return True
                return False
            case SeasonalCheckRunBatchStatus.APPROVED:
                return next_ == SeasonalCheckRunBatchStatus.REJECTED or next_ == SeasonalCheckRunBatchStatus.WITHDRAWN
            case SeasonalCheckRunBatchStatus.REJECTED:
                match next_:
                    case SeasonalCheckRunBatchStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalCheckRunBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal check run batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_total(self) -> float:
        return round(float(self.watermark) - float(self.created_at), 2)

    def copy(self) -> SeasonalCheckRunBatch:
        return SeasonalCheckRunBatch(
            code=self.code,
            name=self.name,
            bytes_scanned=self.bytes_scanned,
            created_at=self.created_at,
            owner_team=self.owner_team,
            unit=self.unit,
            grace_days=self.grace_days,
            attributes=self.attributes,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_seasonal_check_run_batch(code: str, name: str) -> SeasonalCheckRunBatch:
    """Starts a seasonal check run batch in status proposed."""
    return SeasonalCheckRunBatch(
        code=code,
        name=name,
        bytes_scanned=0,
        created_at=0,
        owner_team="",
        unit="",
        grace_days=0,
        attributes={},
        watermark=0,
        status=SeasonalCheckRunBatchStatus.PROPOSED,
    )


class SeasonalCheckRunBatchRule(Protocol):
    """A rule a seasonal check run batch must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalCheckRunBatch) -> list[str]: ...


@dataclass
class SeasonalCheckRunBatchGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalCheckRunBatch) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class SeasonalCheckRunBatchOwnerTeamLengthRule:
    max_length: int

    def check(self, item: SeasonalCheckRunBatch) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalCheckRunBatchRequiredCodeRule:
    message: str

    def check(self, item: SeasonalCheckRunBatch) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalCheckRunBatchRequiredUnitRule:
    message: str

    def check(self, item: SeasonalCheckRunBatch) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalCheckRunBatchValidator:
    """Runs every rule of a seasonal check run batch."""

    rules: list[SeasonalCheckRunBatchRule]

    def validate(self, item: SeasonalCheckRunBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalCheckRunBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalCheckRunBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_check_run_batch_validator() -> SeasonalCheckRunBatchValidator:
    return SeasonalCheckRunBatchValidator(
        rules=[SeasonalCheckRunBatchGraceDaysRangeRule(min=255, max=86400), SeasonalCheckRunBatchOwnerTeamLengthRule(max_length=255), SeasonalCheckRunBatchRequiredCodeRule(message="seasonal check run batch needs a value"), SeasonalCheckRunBatchRequiredUnitRule(message="seasonal check run batch needs this field")],
    )


class SeasonalCheckRunBatchStore(Protocol):
    """Keeps seasonal check run batches by code."""

    def find(self, code: str) -> SeasonalCheckRunBatch | None: ...

    def save(self, item: SeasonalCheckRunBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalCheckRunBatch]: ...


@dataclass
class MemorySeasonalCheckRunBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalCheckRunBatch]
    order: list[str]

    def find(self, code: str) -> SeasonalCheckRunBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalCheckRunBatch) -> None:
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

    def list(self) -> list[SeasonalCheckRunBatch]:
        out: list[SeasonalCheckRunBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_check_run_batch_store() -> SeasonalCheckRunBatchStore:
    return MemorySeasonalCheckRunBatchStore(items={}, order=[])


@dataclass
class CachedSeasonalCheckRunBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalCheckRunBatchStore
    entries: dict[str, SeasonalCheckRunBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalCheckRunBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalCheckRunBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalCheckRunBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalCheckRunBatch]:
        return self.inner.list()


def new_cached_seasonal_check_run_batch_store(
    inner: MemorySeasonalCheckRunBatchStore,
    ttl: int,
    clock: Clock,
) -> SeasonalCheckRunBatchStore:
    return CachedSeasonalCheckRunBatchStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalCheckRunBatchQuery:
    """Selects seasonal check run batches. Empty fields match all."""

    owner_team: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalCheckRunBatch) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalCheckRunBatch]) -> list[SeasonalCheckRunBatch]:
        matched: list[SeasonalCheckRunBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_check_run_batches(
    store: SeasonalCheckRunBatchStore,
    query: SeasonalCheckRunBatchQuery,
) -> list[SeasonalCheckRunBatch]:
    return query.apply(store.list())


@dataclass
class SeasonalCheckRunBatchReport:
    """Totals of seasonal check run batches by owner team."""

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


def build_seasonal_check_run_batch_report(
    title: str,
    items: list[SeasonalCheckRunBatch],
    clock: Clock,
) -> SeasonalCheckRunBatchReport:
    groups: dict[str, list[SeasonalCheckRunBatch]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalCheckRunBatch] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_total()), 2)
        counts[key] = len(members)
    return SeasonalCheckRunBatchReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SeasonalCheckRunBatchDesk:
    """Moves seasonal check run batches through their life cycle and keeps a journal of what it did."""

    store: SeasonalCheckRunBatchStore
    validator: SeasonalCheckRunBatchValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal check run batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalCheckRunBatchStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal check run batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalCheckRunBatchStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_seasonal_check_run_batch_desk(store: SeasonalCheckRunBatchStore, clock: Clock) -> SeasonalCheckRunBatchDesk:
    return SeasonalCheckRunBatchDesk(
        store=store,
        validator=default_seasonal_check_run_batch_validator(),
        clock=clock,
        journal=[],
    )


def probe_seasonal_check_run_batch() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-check-run-batch")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_seasonal_check_run_batch_code(code: str) -> str:
    """Puts a seasonal check run batch code in its canonical SCRB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SCRB-"):
        return clean
    return f"SCRB-{clean.replace(' ', '-')}"


def seasonal_check_run_batch_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 66090.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 66090.0:
            break
        spent += amount
        accepted += 1
    return accepted
