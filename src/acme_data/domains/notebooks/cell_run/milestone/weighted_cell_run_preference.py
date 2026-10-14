"""Weighted cell run preferences: the record, its validation rules, stores, reports, workflow, and policies."""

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


class WeightedCellRunPreferenceStatus(StrEnum):
    """Where a weighted cell run preference is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class WeightedCellRunPreference:
    """A weighted cell run preference as the cell run team keeps it."""

    code: str
    name: str
    freshness_hours: int
    priority: int
    batch_size: int
    model_id: str
    ends_at: int
    window_days: int
    owner_id: str
    job_id: str
    tags: list[str]
    status: WeightedCellRunPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedCellRunPreferenceStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: WeightedCellRunPreferenceStatus) -> bool:
        match self.status:
            case WeightedCellRunPreferenceStatus.IDLE:
                return next_ == WeightedCellRunPreferenceStatus.DRAINING
            case WeightedCellRunPreferenceStatus.WARMING:
                match next_:
                    case WeightedCellRunPreferenceStatus.READY | WeightedCellRunPreferenceStatus.DRAINING:
                        return True
                return False
            case WeightedCellRunPreferenceStatus.READY:
                match next_:
                    case WeightedCellRunPreferenceStatus.DRAINING | WeightedCellRunPreferenceStatus.STOPPED:
                        return True
                return False
            case WeightedCellRunPreferenceStatus.DRAINING:
                match next_:
                    case WeightedCellRunPreferenceStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedCellRunPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted cell run preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_total(self) -> float:
        return round(float(self.freshness_hours) - float(self.priority), 2)

    def copy(self) -> WeightedCellRunPreference:
        return WeightedCellRunPreference(
            code=self.code,
            name=self.name,
            freshness_hours=self.freshness_hours,
            priority=self.priority,
            batch_size=self.batch_size,
            model_id=self.model_id,
            ends_at=self.ends_at,
            window_days=self.window_days,
            owner_id=self.owner_id,
            job_id=self.job_id,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_weighted_cell_run_preference(code: str, name: str) -> WeightedCellRunPreference:
    """Starts a weighted cell run preference in status idle."""
    return WeightedCellRunPreference(
        code=code,
        name=name,
        freshness_hours=0,
        priority=0,
        batch_size=0,
        model_id="",
        ends_at=0,
        window_days=0,
        owner_id="",
        job_id="",
        tags=[],
        status=WeightedCellRunPreferenceStatus.IDLE,
    )


class WeightedCellRunPreferenceRule(Protocol):
    """A rule a weighted cell run preference must pass. Check returns its problems, or none."""

    def check(self, item: WeightedCellRunPreference) -> list[str]: ...


@dataclass
class WeightedCellRunPreferenceModelIdLengthRule:
    max_length: int

    def check(self, item: WeightedCellRunPreference) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedCellRunPreferenceTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: WeightedCellRunPreference) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class WeightedCellRunPreferenceBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: WeightedCellRunPreference) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class WeightedCellRunPreferenceValidator:
    """Runs every rule of a weighted cell run preference."""

    rules: list[WeightedCellRunPreferenceRule]

    def validate(self, item: WeightedCellRunPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedCellRunPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedCellRunPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_cell_run_preference_validator() -> WeightedCellRunPreferenceValidator:
    return WeightedCellRunPreferenceValidator(
        rules=[WeightedCellRunPreferenceModelIdLengthRule(max_length=64), WeightedCellRunPreferenceTagsLimitRule(max_count=120, banned=["legacy", "pending"]), WeightedCellRunPreferenceBatchSizeRangeRule(min=32, max=1000)],
    )


class WeightedCellRunPreferenceStore(Protocol):
    """Keeps weighted cell run preferences by code."""

    def find(self, code: str) -> WeightedCellRunPreference | None: ...

    def save(self, item: WeightedCellRunPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedCellRunPreference]: ...


@dataclass
class MemoryWeightedCellRunPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedCellRunPreference]
    order: list[str]

    def find(self, code: str) -> WeightedCellRunPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedCellRunPreference) -> None:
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

    def list(self) -> list[WeightedCellRunPreference]:
        out: list[WeightedCellRunPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_cell_run_preference_store() -> WeightedCellRunPreferenceStore:
    return MemoryWeightedCellRunPreferenceStore(items={}, order=[])


@dataclass
class CachedWeightedCellRunPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedCellRunPreferenceStore
    entries: dict[str, WeightedCellRunPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedCellRunPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedCellRunPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedCellRunPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedCellRunPreference]:
        return self.inner.list()


def new_cached_weighted_cell_run_preference_store(
    inner: MemoryWeightedCellRunPreferenceStore,
    ttl: int,
    clock: Clock,
) -> WeightedCellRunPreferenceStore:
    return CachedWeightedCellRunPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedCellRunPreferenceQuery:
    """Selects weighted cell run preferences. Empty fields match all."""

    name: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedCellRunPreference) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedCellRunPreference]) -> list[WeightedCellRunPreference]:
        matched: list[WeightedCellRunPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_cell_run_preferences(
    store: WeightedCellRunPreferenceStore,
    query: WeightedCellRunPreferenceQuery,
) -> list[WeightedCellRunPreference]:
    return query.apply(store.list())


@dataclass
class WeightedCellRunPreferenceReport:
    """Totals of weighted cell run preferences by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_weighted_cell_run_preference_report(
    title: str,
    items: list[WeightedCellRunPreference],
    clock: Clock,
) -> WeightedCellRunPreferenceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return WeightedCellRunPreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class WeightedCellRunPreferenceService:
    """Moves weighted cell run preferences through their life cycle and keeps a journal of what it did."""

    store: WeightedCellRunPreferenceStore
    validator: WeightedCellRunPreferenceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted cell run preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedCellRunPreferenceStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted cell run preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedCellRunPreferenceStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_weighted_cell_run_preference_service(
    store: WeightedCellRunPreferenceStore,
    clock: Clock,
) -> WeightedCellRunPreferenceService:
    return WeightedCellRunPreferenceService(
        store=store,
        validator=default_weighted_cell_run_preference_validator(),
        clock=clock,
        journal=[],
    )


def normalize_weighted_cell_run_preference_code(code: str) -> str:
    """Puts a weighted cell run preference code in its canonical WCRP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WCRP-"):
        return clean
    return f"WCRP-{clean.replace(' ', '-')}"


def probe_weighted_cell_run_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-cell-run-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
