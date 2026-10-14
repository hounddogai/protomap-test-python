"""Backfill targets: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BackfillTargetStatus(StrEnum):
    """Where a backfill target is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class BackfillTarget:
    """A backfill target as the backfill team keeps it."""

    code: str
    title: str
    rate: float
    job_id: str
    bytes_scanned: int
    channel: str
    batch_size: int
    revision: int
    source: str
    external_ref: str
    summary: str
    status: BackfillTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BackfillTargetStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: BackfillTargetStatus) -> bool:
        match self.status:
            case BackfillTargetStatus.CREATED:
                return next_ == BackfillTargetStatus.RETIRED
            case BackfillTargetStatus.VALIDATED:
                return next_ == BackfillTargetStatus.PUBLISHED or next_ == BackfillTargetStatus.RETIRED
            case BackfillTargetStatus.PUBLISHED:
                match next_:
                    case BackfillTargetStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: BackfillTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"backfill target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def projected_load(self) -> float:
        return round(float(self.batch_size) * float(self.revision), 2)

    def copy(self) -> BackfillTarget:
        return BackfillTarget(
            code=self.code,
            title=self.title,
            rate=self.rate,
            job_id=self.job_id,
            bytes_scanned=self.bytes_scanned,
            channel=self.channel,
            batch_size=self.batch_size,
            revision=self.revision,
            source=self.source,
            external_ref=self.external_ref,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_backfill_target(code: str, title: str) -> BackfillTarget:
    """Starts a backfill target in status created."""
    return BackfillTarget(
        code=code,
        title=title,
        rate=0.0,
        job_id="",
        bytes_scanned=0,
        channel="",
        batch_size=0,
        revision=0,
        source="",
        external_ref="",
        summary="",
        status=BackfillTargetStatus.CREATED,
    )


class BackfillTargetRule(Protocol):
    """A rule a backfill target must pass. Check returns its problems, or none."""

    def check(self, item: BackfillTarget) -> list[str]: ...


@dataclass
class BackfillTargetAllowedTitleRule:
    allowed: list[str]

    def check(self, item: BackfillTarget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is unknown"]
        return []


@dataclass
class BackfillTargetChannelLengthRule:
    max_length: int

    def check(self, item: BackfillTarget) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BackfillTargetJobIdLengthRule:
    max_length: int

    def check(self, item: BackfillTarget) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BackfillTargetRequiredCodeRule:
    message: str

    def check(self, item: BackfillTarget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BackfillTargetBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: BackfillTarget) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class BackfillTargetRequiredChannelRule:
    message: str

    def check(self, item: BackfillTarget) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class BackfillTargetValidator:
    """Runs every rule of a backfill target."""

    rules: list[BackfillTargetRule]

    def validate(self, item: BackfillTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BackfillTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BackfillTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_backfill_target_validator() -> BackfillTargetValidator:
    return BackfillTargetValidator(
        rules=[BackfillTargetAllowedTitleRule(allowed=["global"]), BackfillTargetChannelLengthRule(max_length=32), BackfillTargetJobIdLengthRule(max_length=1000), BackfillTargetRequiredCodeRule(message="backfill target needs an entry"), BackfillTargetBatchSizeRangeRule(min=120, max=255), BackfillTargetRequiredChannelRule(message="backfill target needs a value")],
    )


class BackfillTargetStore(Protocol):
    """Keeps backfill targets by code."""

    def find(self, code: str) -> BackfillTarget | None: ...

    def save(self, item: BackfillTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BackfillTarget]: ...


@dataclass
class MemoryBackfillTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BackfillTarget]
    order: list[str]

    def find(self, code: str) -> BackfillTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BackfillTarget) -> None:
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

    def list(self) -> list[BackfillTarget]:
        out: list[BackfillTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_backfill_target_store() -> BackfillTargetStore:
    return MemoryBackfillTargetStore(items={}, order=[])


@dataclass
class CachedBackfillTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBackfillTargetStore
    entries: dict[str, BackfillTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BackfillTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BackfillTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BackfillTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BackfillTarget]:
        return self.inner.list()


def new_cached_backfill_target_store(
    inner: MemoryBackfillTargetStore,
    ttl: int,
    clock: Clock,
) -> BackfillTargetStore:
    return CachedBackfillTargetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BackfillTargetQuery:
    """Selects backfill targets. Empty fields match all."""

    channel: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: BackfillTarget) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BackfillTarget]) -> list[BackfillTarget]:
        matched: list[BackfillTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_backfill_targets(store: BackfillTargetStore, query: BackfillTargetQuery) -> list[BackfillTarget]:
    return query.apply(store.list())


@dataclass
class BackfillTargetReport:
    """Totals of backfill targets by channel."""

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


def build_backfill_target_report(title: str, items: list[BackfillTarget], clock: Clock) -> BackfillTargetReport:
    groups: dict[str, list[BackfillTarget]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BackfillTarget] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return BackfillTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BackfillTargetDesk:
    """Moves backfill targets through their life cycle and keeps a journal of what it did."""

    store: BackfillTargetStore
    validator: BackfillTargetValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"backfill target {code} not found")
        self.validator.require_valid(item)
        item.move_to(BackfillTargetStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"backfill target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BackfillTargetStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_backfill_target_desk(store: BackfillTargetStore, clock: Clock) -> BackfillTargetDesk:
    return BackfillTargetDesk(store=store, validator=default_backfill_target_validator(), clock=clock, journal=[])


def backfill_target_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def backfill_target_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 7460.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 7460.0:
            break
        spent += amount
        accepted += 1
    return accepted


def backfill_target_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.15
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
