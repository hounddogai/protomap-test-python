"""Manual topic targets: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualTopicTargetStatus(StrEnum):
    """Where a manual topic target is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ManualTopicTarget:
    """One manual topic target, with what the planners need to act on it."""

    code: str
    title: str
    version: int
    weight: float
    summary: str
    schema_version: int
    status: ManualTopicTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualTopicTargetStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ManualTopicTargetStatus) -> bool:
        match self.status:
            case ManualTopicTargetStatus.NEW:
                return next_ == ManualTopicTargetStatus.QUEUED or next_ == ManualTopicTargetStatus.RUNNING
            case ManualTopicTargetStatus.QUEUED:
                match next_:
                    case ManualTopicTargetStatus.RUNNING | ManualTopicTargetStatus.FAILED:
                        return True
                return False
            case ManualTopicTargetStatus.RUNNING:
                return next_ == ManualTopicTargetStatus.DONE
            case ManualTopicTargetStatus.DONE:
                return next_ == ManualTopicTargetStatus.FAILED
        return False

    def move_to(self, next_: ManualTopicTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual topic target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def adjusted_exposure(self) -> float:
        return round(self.weight + float(self.schema_version), 2)

    def copy(self) -> ManualTopicTarget:
        return ManualTopicTarget(
            code=self.code,
            title=self.title,
            version=self.version,
            weight=self.weight,
            summary=self.summary,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_manual_topic_target(code: str, title: str) -> ManualTopicTarget:
    """Starts a manual topic target in status new."""
    return ManualTopicTarget(
        code=code,
        title=title,
        version=0,
        weight=0.0,
        summary="",
        schema_version=0,
        status=ManualTopicTargetStatus.NEW,
    )


class ManualTopicTargetRule(Protocol):
    """A rule a manual topic target must pass. Check returns its problems, or none."""

    def check(self, item: ManualTopicTarget) -> list[str]: ...


@dataclass
class ManualTopicTargetSummaryLengthRule:
    max_length: int

    def check(self, item: ManualTopicTarget) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualTopicTargetRequiredTitleRule:
    message: str

    def check(self, item: ManualTopicTarget) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualTopicTargetWeightRangeRule:
    min: float
    max: float

    def check(self, item: ManualTopicTarget) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class ManualTopicTargetSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: ManualTopicTarget) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class ManualTopicTargetValidator:
    """Runs every rule of a manual topic target."""

    rules: list[ManualTopicTargetRule]

    def validate(self, item: ManualTopicTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualTopicTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualTopicTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_topic_target_validator() -> ManualTopicTargetValidator:
    return ManualTopicTargetValidator(
        rules=[ManualTopicTargetSummaryLengthRule(max_length=255), ManualTopicTargetRequiredTitleRule(message="manual topic target needs this field"), ManualTopicTargetWeightRangeRule(min=2.7, max=2479.3), ManualTopicTargetSchemaVersionRangeRule(min=255, max=86400)],
    )


class ManualTopicTargetStore(Protocol):
    """Keeps manual topic targets by code."""

    def find(self, code: str) -> ManualTopicTarget | None: ...

    def save(self, item: ManualTopicTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualTopicTarget]: ...


@dataclass
class MemoryManualTopicTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualTopicTarget]
    order: list[str]

    def find(self, code: str) -> ManualTopicTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualTopicTarget) -> None:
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

    def list(self) -> list[ManualTopicTarget]:
        out: list[ManualTopicTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_topic_target_store() -> ManualTopicTargetStore:
    return MemoryManualTopicTargetStore(items={}, order=[])


@dataclass
class CachedManualTopicTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualTopicTargetStore
    entries: dict[str, ManualTopicTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualTopicTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualTopicTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualTopicTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualTopicTarget]:
        return self.inner.list()


def new_cached_manual_topic_target_store(
    inner: MemoryManualTopicTargetStore,
    ttl: int,
    clock: Clock,
) -> ManualTopicTargetStore:
    return CachedManualTopicTargetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ManualTopicTargetQuery:
    """Selects manual topic targets. Empty fields match all."""

    title: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualTopicTarget) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualTopicTarget]) -> list[ManualTopicTarget]:
        matched: list[ManualTopicTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_topic_targets(
    store: ManualTopicTargetStore,
    query: ManualTopicTargetQuery,
) -> list[ManualTopicTarget]:
    return query.apply(store.list())


@dataclass
class ManualTopicTargetView:
    """How screens and exports show a manual topic target."""

    code: str
    title: str
    version: str
    weight: str
    summary: str
    schema_version_text: str
    status_label: str


def to_manual_topic_target_view(item: ManualTopicTarget) -> ManualTopicTargetView:
    return ManualTopicTargetView(
        code=item.code,
        title=truncate(item.title, 40),
        version=str(item.version),
        weight=format(item.weight, ".2f"),
        summary=truncate(item.summary, 40),
        schema_version_text=str(item.schema_version),
        status_label=f"{item.status}".upper(),
    )


def to_manual_topic_target_views(items: list[ManualTopicTarget]) -> list[ManualTopicTargetView]:
    views: list[ManualTopicTargetView] = []
    for item in items:
        views.append(to_manual_topic_target_view(item))
    return views


def sum_manual_topic_target_view(view: ManualTopicTargetView) -> float:
    parsed_version = int(view.version)
    parsed_weight = float(view.weight)
    parsed_schema_version = int(view.schema_version_text)
    return float(parsed_version) + parsed_weight + float(parsed_schema_version)


@dataclass
class ManualTopicTargetReport:
    """Totals of manual topic targets by title."""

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


def build_manual_topic_target_report(
    title: str,
    items: list[ManualTopicTarget],
    clock: Clock,
) -> ManualTopicTargetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return ManualTopicTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualTopicTargetService:
    """Moves manual topic targets through their life cycle and keeps a journal of what it did."""

    store: ManualTopicTargetStore
    validator: ManualTopicTargetValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual topic target {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualTopicTargetStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual topic target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualTopicTargetStatus.FAILED)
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


def new_manual_topic_target_service(store: ManualTopicTargetStore, clock: Clock) -> ManualTopicTargetService:
    return ManualTopicTargetService(
        store=store,
        validator=default_manual_topic_target_validator(),
        clock=clock,
        journal=[],
    )


def manual_topic_target_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 90467.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 90467.0:
            break
        spent += amount
        accepted += 1
    return accepted


def manual_topic_target_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
