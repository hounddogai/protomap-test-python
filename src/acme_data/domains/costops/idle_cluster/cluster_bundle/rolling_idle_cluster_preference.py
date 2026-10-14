"""Rolling idle cluster preferences: the record, its validation rules, stores, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RollingIdleClusterPreferenceStatus(StrEnum):
    """Where a rolling idle cluster preference is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RollingIdleClusterPreference:
    """One rolling idle cluster preference, with what the planners need to act on it."""

    code: str
    name: str
    priority: int
    tags: list[str]
    watermark: int
    version: int
    partition: str
    checksum: str
    reviewer: str
    window_days: int
    status: RollingIdleClusterPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingIdleClusterPreferenceStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RollingIdleClusterPreferenceStatus) -> bool:
        match self.status:
            case RollingIdleClusterPreferenceStatus.NEW:
                return next_ == RollingIdleClusterPreferenceStatus.QUEUED or next_ == RollingIdleClusterPreferenceStatus.FAILED
            case RollingIdleClusterPreferenceStatus.QUEUED:
                match next_:
                    case RollingIdleClusterPreferenceStatus.RUNNING | RollingIdleClusterPreferenceStatus.FAILED:
                        return True
                return False
            case RollingIdleClusterPreferenceStatus.RUNNING:
                return next_ == RollingIdleClusterPreferenceStatus.DONE or next_ == RollingIdleClusterPreferenceStatus.FAILED
            case RollingIdleClusterPreferenceStatus.DONE:
                return next_ == RollingIdleClusterPreferenceStatus.FAILED
        return False

    def move_to(self, next_: RollingIdleClusterPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling idle cluster preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_total(self) -> float:
        return round(float(self.priority) * float(self.watermark), 2)

    def copy(self) -> RollingIdleClusterPreference:
        return RollingIdleClusterPreference(
            code=self.code,
            name=self.name,
            priority=self.priority,
            tags=self.tags,
            watermark=self.watermark,
            version=self.version,
            partition=self.partition,
            checksum=self.checksum,
            reviewer=self.reviewer,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_rolling_idle_cluster_preference(code: str, name: str) -> RollingIdleClusterPreference:
    """Starts a rolling idle cluster preference in status new."""
    return RollingIdleClusterPreference(
        code=code,
        name=name,
        priority=0,
        tags=[],
        watermark=0,
        version=0,
        partition="",
        checksum="",
        reviewer="",
        window_days=0,
        status=RollingIdleClusterPreferenceStatus.NEW,
    )


class RollingIdleClusterPreferenceRule(Protocol):
    """A rule a rolling idle cluster preference must pass. Check returns its problems, or none."""

    def check(self, item: RollingIdleClusterPreference) -> list[str]: ...


@dataclass
class RollingIdleClusterPreferenceNameLengthRule:
    max_length: int

    def check(self, item: RollingIdleClusterPreference) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingIdleClusterPreferenceWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: RollingIdleClusterPreference) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingIdleClusterPreferenceCodeLengthRule:
    max_length: int

    def check(self, item: RollingIdleClusterPreference) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingIdleClusterPreferenceRequiredNameRule:
    message: str

    def check(self, item: RollingIdleClusterPreference) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingIdleClusterPreferenceVersionRangeRule:
    min: int
    max: int

    def check(self, item: RollingIdleClusterPreference) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class RollingIdleClusterPreferenceChecksumLengthRule:
    max_length: int

    def check(self, item: RollingIdleClusterPreference) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingIdleClusterPreferenceValidator:
    """Runs every rule of a rolling idle cluster preference."""

    rules: list[RollingIdleClusterPreferenceRule]

    def validate(self, item: RollingIdleClusterPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingIdleClusterPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingIdleClusterPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_idle_cluster_preference_validator() -> RollingIdleClusterPreferenceValidator:
    return RollingIdleClusterPreferenceValidator(
        rules=[RollingIdleClusterPreferenceNameLengthRule(max_length=3600), RollingIdleClusterPreferenceWatermarkRangeRule(min=120, max=255), RollingIdleClusterPreferenceCodeLengthRule(max_length=32), RollingIdleClusterPreferenceRequiredNameRule(message="rolling idle cluster preference needs a value"), RollingIdleClusterPreferenceVersionRangeRule(min=80, max=80), RollingIdleClusterPreferenceChecksumLengthRule(max_length=1000)],
    )


class RollingIdleClusterPreferenceStore(Protocol):
    """Keeps rolling idle cluster preferences by code."""

    def find(self, code: str) -> RollingIdleClusterPreference | None: ...

    def save(self, item: RollingIdleClusterPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingIdleClusterPreference]: ...


@dataclass
class MemoryRollingIdleClusterPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingIdleClusterPreference]
    order: list[str]

    def find(self, code: str) -> RollingIdleClusterPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingIdleClusterPreference) -> None:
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

    def list(self) -> list[RollingIdleClusterPreference]:
        out: list[RollingIdleClusterPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_idle_cluster_preference_store() -> RollingIdleClusterPreferenceStore:
    return MemoryRollingIdleClusterPreferenceStore(items={}, order=[])


@dataclass
class CachedRollingIdleClusterPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingIdleClusterPreferenceStore
    entries: dict[str, RollingIdleClusterPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingIdleClusterPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingIdleClusterPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingIdleClusterPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingIdleClusterPreference]:
        return self.inner.list()


def new_cached_rolling_idle_cluster_preference_store(
    inner: MemoryRollingIdleClusterPreferenceStore,
    ttl: int,
    clock: Clock,
) -> RollingIdleClusterPreferenceStore:
    return CachedRollingIdleClusterPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingIdleClusterPreferenceQuery:
    """Selects rolling idle cluster preferences. Empty fields match all."""

    name: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingIdleClusterPreference) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingIdleClusterPreference]) -> list[RollingIdleClusterPreference]:
        matched: list[RollingIdleClusterPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_idle_cluster_preferences(
    store: RollingIdleClusterPreferenceStore,
    query: RollingIdleClusterPreferenceQuery,
) -> list[RollingIdleClusterPreference]:
    return query.apply(store.list())


@dataclass
class RollingIdleClusterPreferenceView:
    """How screens and exports show a rolling idle cluster preference."""

    code: str
    name_text: str
    priority: str
    watermark: str
    version: str
    partition: str
    checksum: str
    reviewer: str
    window_days: str
    status_label: str


def to_rolling_idle_cluster_preference_view(item: RollingIdleClusterPreference) -> RollingIdleClusterPreferenceView:
    return RollingIdleClusterPreferenceView(
        code=truncate(item.code, 64),
        name_text=truncate(item.name, 40),
        priority=str(item.priority),
        watermark=str(item.watermark),
        version=str(item.version),
        partition=truncate(item.partition, 64),
        checksum=item.checksum,
        reviewer=item.reviewer,
        window_days=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_idle_cluster_preference_views(
    items: list[RollingIdleClusterPreference],
) -> list[RollingIdleClusterPreferenceView]:
    views: list[RollingIdleClusterPreferenceView] = []
    for item in items:
        views.append(to_rolling_idle_cluster_preference_view(item))
    return views


def sum_rolling_idle_cluster_preference_view(view: RollingIdleClusterPreferenceView) -> float:
    parsed_priority = int(view.priority)
    parsed_watermark = int(view.watermark)
    parsed_version = int(view.version)
    return float(parsed_priority) + float(parsed_watermark) + float(parsed_version)


@dataclass
class RollingIdleClusterPreferenceReport:
    """Totals of rolling idle cluster preferences by name."""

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


def build_rolling_idle_cluster_preference_report(
    title: str,
    items: list[RollingIdleClusterPreference],
    clock: Clock,
) -> RollingIdleClusterPreferenceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return RollingIdleClusterPreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RollingIdleClusterPreferenceManager:
    """Moves rolling idle cluster preferences through their life cycle and keeps a journal of what it did."""

    store: RollingIdleClusterPreferenceStore
    validator: RollingIdleClusterPreferenceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling idle cluster preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingIdleClusterPreferenceStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling idle cluster preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingIdleClusterPreferenceStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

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


def new_rolling_idle_cluster_preference_manager(
    store: RollingIdleClusterPreferenceStore,
    clock: Clock,
) -> RollingIdleClusterPreferenceManager:
    return RollingIdleClusterPreferenceManager(
        store=store,
        validator=default_rolling_idle_cluster_preference_validator(),
        clock=clock,
        journal=[],
    )


def rolling_idle_cluster_preference_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 424.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 424.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_rolling_idle_cluster_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
