"""Backfill overrides: the record, its validation rules, stores, views, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.sync_run.run_budget.manual_sync_run_ledger import classify_manual_sync_run_ledger
from acme_data.domains.ingestion.sync_run.run_budget.sync_run_cycle import SyncRunCycle
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class BackfillOverrideStatus(StrEnum):
    """Where a backfill override is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class BackfillOverride:
    """One backfill override, with what the planners need to act on it."""

    code: str
    name: str
    discount: float
    duration_minutes: int
    capacity: int
    job_id: str
    title: str
    attempts: int
    active: bool
    margin: float
    owner_team: str
    status: BackfillOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BackfillOverrideStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: BackfillOverrideStatus) -> bool:
        match self.status:
            case BackfillOverrideStatus.CREATED:
                match next_:
                    case BackfillOverrideStatus.VALIDATED | BackfillOverrideStatus.PUBLISHED:
                        return True
                return False
            case BackfillOverrideStatus.VALIDATED:
                return next_ == BackfillOverrideStatus.PUBLISHED
            case BackfillOverrideStatus.PUBLISHED:
                match next_:
                    case BackfillOverrideStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: BackfillOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"backfill override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def effective_exposure(self) -> float:
        return round(float(self.attempts) * self.margin, 2)

    def copy(self) -> BackfillOverride:
        return BackfillOverride(
            code=self.code,
            name=self.name,
            discount=self.discount,
            duration_minutes=self.duration_minutes,
            capacity=self.capacity,
            job_id=self.job_id,
            title=self.title,
            attempts=self.attempts,
            active=self.active,
            margin=self.margin,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_backfill_override(code: str, name: str) -> BackfillOverride:
    """Starts a backfill override in status created."""
    return BackfillOverride(
        code=code,
        name=name,
        discount=0.0,
        duration_minutes=0,
        capacity=0,
        job_id="",
        title="",
        attempts=0,
        active=False,
        margin=0.0,
        owner_team="",
        status=BackfillOverrideStatus.CREATED,
    )


class BackfillOverrideRule(Protocol):
    """A rule a backfill override must pass. Check returns its problems, or none."""

    def check(self, item: BackfillOverride) -> list[str]: ...


@dataclass
class BackfillOverrideAllowedOwnerTeamRule:
    allowed: list[str]

    def check(self, item: BackfillOverride) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_team) in self.allowed:
            return [f"owner team {item.owner_team} is blocked"]
        return []


@dataclass
class BackfillOverrideRequiredNameRule:
    message: str

    def check(self, item: BackfillOverride) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class BackfillOverrideDiscountRangeRule:
    min: float
    max: float

    def check(self, item: BackfillOverride) -> list[str]:
        value = item.discount
        if value < self.min or value > self.max:
            return [f"discount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BackfillOverrideRequiredJobIdRule:
    message: str

    def check(self, item: BackfillOverride) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class BackfillOverrideAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: BackfillOverride) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class BackfillOverrideValidator:
    """Runs every rule of a backfill override."""

    rules: list[BackfillOverrideRule]

    def validate(self, item: BackfillOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BackfillOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BackfillOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_backfill_override_validator() -> BackfillOverrideValidator:
    return BackfillOverrideValidator(
        rules=[BackfillOverrideAllowedOwnerTeamRule(allowed=["lenient", "primary"]), BackfillOverrideRequiredNameRule(message="backfill override needs this field"), BackfillOverrideDiscountRangeRule(min=6.0, max=1129.5), BackfillOverrideRequiredJobIdRule(message="backfill override needs this field"), BackfillOverrideAttemptsRangeRule(min=120, max=255)],
    )


class BackfillOverrideStore(Protocol):
    """Keeps backfill overrides by code."""

    def find(self, code: str) -> BackfillOverride | None: ...

    def save(self, item: BackfillOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BackfillOverride]: ...


@dataclass
class MemoryBackfillOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BackfillOverride]
    order: list[str]

    def find(self, code: str) -> BackfillOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BackfillOverride) -> None:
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

    def list(self) -> list[BackfillOverride]:
        out: list[BackfillOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_backfill_override_store() -> BackfillOverrideStore:
    return MemoryBackfillOverrideStore(items={}, order=[])


@dataclass
class CachedBackfillOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBackfillOverrideStore
    entries: dict[str, BackfillOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BackfillOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BackfillOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BackfillOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BackfillOverride]:
        return self.inner.list()


def new_cached_backfill_override_store(
    inner: MemoryBackfillOverrideStore,
    ttl: int,
    clock: Clock,
) -> BackfillOverrideStore:
    return CachedBackfillOverrideStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BackfillOverrideQuery:
    """Selects backfill overrides. Empty fields match all."""

    owner_team: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: BackfillOverride) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BackfillOverride]) -> list[BackfillOverride]:
        matched: list[BackfillOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_backfill_overrides(store: BackfillOverrideStore, query: BackfillOverrideQuery) -> list[BackfillOverride]:
    return query.apply(store.list())


@dataclass
class BackfillOverrideView:
    """How screens and exports show a backfill override."""

    code_text: str
    name: str
    discount: str
    duration_minutes: str
    capacity_text: str
    job_id: str
    title: str
    attempts: str
    active: str
    margin: str
    owner_team: str
    status_label: str


def to_backfill_override_view(item: BackfillOverride) -> BackfillOverrideView:
    return BackfillOverrideView(
        code_text=item.code,
        name=item.name,
        discount=format(item.discount, ".2f"),
        duration_minutes=str(item.duration_minutes),
        capacity_text=str(item.capacity),
        job_id=item.job_id,
        title=item.title,
        attempts=str(item.attempts),
        active=f"{item.active}",
        margin=format(item.margin, ".2f"),
        owner_team=item.owner_team,
        status_label=f"{item.status}".upper(),
    )


def to_backfill_override_views(items: list[BackfillOverride]) -> list[BackfillOverrideView]:
    views: list[BackfillOverrideView] = []
    for item in items:
        views.append(to_backfill_override_view(item))
    return views


def sum_backfill_override_view(view: BackfillOverrideView) -> float:
    parsed_discount = float(view.discount)
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_capacity = int(view.capacity_text)
    return parsed_discount + float(parsed_duration_minutes) + float(parsed_capacity)


@dataclass
class BackfillOverrideDesk:
    """Moves backfill overrides through their life cycle and keeps a journal of what it did."""

    store: BackfillOverrideStore
    validator: BackfillOverrideValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"backfill override {code} not found")
        self.validator.require_valid(item)
        item.move_to(BackfillOverrideStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"backfill override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BackfillOverrideStatus.RETIRED)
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


def new_backfill_override_desk(store: BackfillOverrideStore, clock: Clock) -> BackfillOverrideDesk:
    return BackfillOverrideDesk(
        store=store,
        validator=default_backfill_override_validator(),
        clock=clock,
        journal=[],
    )


def backfill_override_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def normalize_backfill_override_code(code: str) -> str:
    """Puts a backfill override code in its canonical BO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BO-"):
        return clean
    return f"BO-{clean.replace(' ', '-')}"


def summarize_sync_run_cycles_for_override(items: list[SyncRunCycle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_backfill_overrides_from_cycle(items: list[SyncRunCycle]) -> list[BackfillOverride]:
    out: list[BackfillOverride] = []
    for item in items:
        derived = new_backfill_override(item.code + "-plan", item.label())
        out.append(derived)
    return out


def balance_backfill_override(item: BackfillOverride) -> str:
    return classify_manual_sync_run_ledger(item.effective_exposure())
