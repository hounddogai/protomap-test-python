"""Profile rollups: the record, its validation rules, stores, views, reports, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.incident.schedule.incident_metric import (
    IncidentMetric,
    normalize_incident_metric_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ProfileRollupStatus(StrEnum):
    """Where a profile rollup is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ProfileRollup:
    """The record of a profile rollup and its current status."""

    code: str
    name: str
    locale: str
    window_days: int
    maximum: float
    priority: int
    batch_size: int
    status: ProfileRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ProfileRollupStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ProfileRollupStatus) -> bool:
        match self.status:
            case ProfileRollupStatus.NEW:
                return next_ == ProfileRollupStatus.QUEUED or next_ == ProfileRollupStatus.FAILED
            case ProfileRollupStatus.QUEUED:
                match next_:
                    case ProfileRollupStatus.RUNNING | ProfileRollupStatus.DONE:
                        return True
                return False
            case ProfileRollupStatus.RUNNING:
                return next_ == ProfileRollupStatus.DONE
            case ProfileRollupStatus.DONE:
                return next_ == ProfileRollupStatus.FAILED
        return False

    def move_to(self, next_: ProfileRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"profile rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def effective_total(self) -> float:
        return round(float(self.batch_size) + self.maximum, 2)

    def copy(self) -> ProfileRollup:
        return ProfileRollup(
            code=self.code,
            name=self.name,
            locale=self.locale,
            window_days=self.window_days,
            maximum=self.maximum,
            priority=self.priority,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_profile_rollup(code: str, name: str) -> ProfileRollup:
    """Starts a profile rollup in status new."""
    return ProfileRollup(
        code=code,
        name=name,
        locale="",
        window_days=0,
        maximum=0.0,
        priority=0,
        batch_size=0,
        status=ProfileRollupStatus.NEW,
    )


class ProfileRollupRule(Protocol):
    """A rule a profile rollup must pass. Check returns its problems, or none."""

    def check(self, item: ProfileRollup) -> list[str]: ...


@dataclass
class ProfileRollupRequiredLocaleRule:
    message: str

    def check(self, item: ProfileRollup) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class ProfileRollupCodePrefixRule:
    prefix: str

    def check(self, item: ProfileRollup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ProfileRollupBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: ProfileRollup) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class ProfileRollupValidator:
    """Runs every rule of a profile rollup."""

    rules: list[ProfileRollupRule]

    def validate(self, item: ProfileRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ProfileRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ProfileRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_profile_rollup_validator() -> ProfileRollupValidator:
    return ProfileRollupValidator(
        rules=[ProfileRollupRequiredLocaleRule(message="profile rollup needs this field"), ProfileRollupCodePrefixRule(prefix="X"), ProfileRollupBatchSizeRangeRule(min=3600, max=86400)],
    )


class ProfileRollupStore(Protocol):
    """Keeps profile rollups by code."""

    def find(self, code: str) -> ProfileRollup | None: ...

    def save(self, item: ProfileRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ProfileRollup]: ...


@dataclass
class MemoryProfileRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ProfileRollup]
    order: list[str]

    def find(self, code: str) -> ProfileRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ProfileRollup) -> None:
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

    def list(self) -> list[ProfileRollup]:
        out: list[ProfileRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_profile_rollup_store() -> ProfileRollupStore:
    return MemoryProfileRollupStore(items={}, order=[])


@dataclass
class CachedProfileRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryProfileRollupStore
    entries: dict[str, ProfileRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ProfileRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ProfileRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ProfileRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ProfileRollup]:
        return self.inner.list()


def new_cached_profile_rollup_store(inner: MemoryProfileRollupStore, ttl: int, clock: Clock) -> ProfileRollupStore:
    return CachedProfileRollupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ProfileRollupQuery:
    """Selects profile rollups. Empty fields match all."""

    locale: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: ProfileRollup) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ProfileRollup]) -> list[ProfileRollup]:
        matched: list[ProfileRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_profile_rollups(store: ProfileRollupStore, query: ProfileRollupQuery) -> list[ProfileRollup]:
    return query.apply(store.list())


@dataclass
class ProfileRollupView:
    """How screens and exports show a profile rollup."""

    code_text: str
    name: str
    locale: str
    window_days: str
    maximum_text: str
    priority: str
    batch_size_text: str
    status_label: str


def to_profile_rollup_view(item: ProfileRollup) -> ProfileRollupView:
    return ProfileRollupView(
        code_text=truncate(item.code, 40),
        name=item.name,
        locale=truncate(item.locale, 80),
        window_days=str(item.window_days),
        maximum_text=format(item.maximum, ".2f"),
        priority=str(item.priority),
        batch_size_text=str(item.batch_size),
        status_label=f"{item.status}".upper(),
    )


def to_profile_rollup_views(items: list[ProfileRollup]) -> list[ProfileRollupView]:
    views: list[ProfileRollupView] = []
    for item in items:
        views.append(to_profile_rollup_view(item))
    return views


def sum_profile_rollup_view(view: ProfileRollupView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_maximum = float(view.maximum_text)
    parsed_priority = int(view.priority)
    return float(parsed_window_days) + parsed_maximum + float(parsed_priority)


@dataclass
class ProfileRollupReport:
    """Totals of profile rollups by locale."""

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


def build_profile_rollup_report(title: str, items: list[ProfileRollup], clock: Clock) -> ProfileRollupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return ProfileRollupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ProfileRollupDesk:
    """Moves profile rollups through their life cycle and keeps a journal of what it did."""

    store: ProfileRollupStore
    validator: ProfileRollupValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"profile rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(ProfileRollupStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"profile rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ProfileRollupStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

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


def new_profile_rollup_desk(store: ProfileRollupStore, clock: Clock) -> ProfileRollupDesk:
    return ProfileRollupDesk(store=store, validator=default_profile_rollup_validator(), clock=clock, journal=[])


def profile_rollup_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 76406.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 76406.0:
            break
        spent += amount
        accepted += 1
    return accepted


def profile_rollup_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def summarize_incident_metrics_for_rollup(items: list[IncidentMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_profile_rollups_from_metric(items: list[IncidentMetric]) -> list[ProfileRollup]:
    out: list[ProfileRollup] = []
    for item in items:
        derived = new_profile_rollup(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def normalize_profile_rollup(item: ProfileRollup) -> str:
    return normalize_incident_metric_code(item.code)
