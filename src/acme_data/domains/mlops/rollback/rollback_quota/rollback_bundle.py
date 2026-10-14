"""Rollback bundles: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RollbackBundleStatus(StrEnum):
    """Where a rollback bundle is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RollbackBundle:
    """A rollback bundle. Its code is unique within a tenant."""

    code: str
    name: str
    visible: bool
    minimum: float
    threshold: float
    rate: float
    timezone: str
    duration_minutes: int
    contact_email: str
    channel: str
    status: RollbackBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollbackBundleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RollbackBundleStatus) -> bool:
        match self.status:
            case RollbackBundleStatus.CREATED:
                match next_:
                    case RollbackBundleStatus.VALIDATED | RollbackBundleStatus.PUBLISHED:
                        return True
                return False
            case RollbackBundleStatus.VALIDATED:
                match next_:
                    case RollbackBundleStatus.PUBLISHED:
                        return True
                return False
            case RollbackBundleStatus.PUBLISHED:
                match next_:
                    case RollbackBundleStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RollbackBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rollback bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'rollback bundle'} {self.code}"

    def effective_value(self) -> float:
        return round(self.rate - self.minimum, 2)

    def copy(self) -> RollbackBundle:
        return RollbackBundle(
            code=self.code,
            name=self.name,
            visible=self.visible,
            minimum=self.minimum,
            threshold=self.threshold,
            rate=self.rate,
            timezone=self.timezone,
            duration_minutes=self.duration_minutes,
            contact_email=self.contact_email,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_rollback_bundle(code: str, name: str) -> RollbackBundle:
    """Starts a rollback bundle in status created."""
    return RollbackBundle(
        code=code,
        name=name,
        visible=False,
        minimum=0.0,
        threshold=0.0,
        rate=0.0,
        timezone="",
        duration_minutes=0,
        contact_email="",
        channel="",
        status=RollbackBundleStatus.CREATED,
    )


class RollbackBundleRule(Protocol):
    """A rule a rollback bundle must pass. Check returns its problems, or none."""

    def check(self, item: RollbackBundle) -> list[str]: ...


@dataclass
class RollbackBundleRateRangeRule:
    min: float
    max: float

    def check(self, item: RollbackBundle) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class RollbackBundleRequiredCodeRule:
    message: str

    def check(self, item: RollbackBundle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollbackBundleMinimumRangeRule:
    min: float
    max: float

    def check(self, item: RollbackBundle) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class RollbackBundleTimezoneLengthRule:
    max_length: int

    def check(self, item: RollbackBundle) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollbackBundleRequiredContactEmailRule:
    message: str

    def check(self, item: RollbackBundle) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class RollbackBundleValidator:
    """Runs every rule of a rollback bundle."""

    rules: list[RollbackBundleRule]

    def validate(self, item: RollbackBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollbackBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollbackBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rollback_bundle_validator() -> RollbackBundleValidator:
    return RollbackBundleValidator(
        rules=[RollbackBundleRateRangeRule(min=9.0, max=4531.8), RollbackBundleRequiredCodeRule(message="rollback bundle needs a value"), RollbackBundleMinimumRangeRule(min=7.6, max=2154.0), RollbackBundleTimezoneLengthRule(max_length=16), RollbackBundleRequiredContactEmailRule(message="rollback bundle needs a value")],
    )


class RollbackBundleStore(Protocol):
    """Keeps rollback bundles by code."""

    def find(self, code: str) -> RollbackBundle | None: ...

    def save(self, item: RollbackBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollbackBundle]: ...


@dataclass
class MemoryRollbackBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollbackBundle]
    order: list[str]

    def find(self, code: str) -> RollbackBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollbackBundle) -> None:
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

    def list(self) -> list[RollbackBundle]:
        out: list[RollbackBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rollback_bundle_store() -> RollbackBundleStore:
    return MemoryRollbackBundleStore(items={}, order=[])


@dataclass
class CachedRollbackBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollbackBundleStore
    entries: dict[str, RollbackBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollbackBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollbackBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollbackBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollbackBundle]:
        return self.inner.list()


def new_cached_rollback_bundle_store(
    inner: MemoryRollbackBundleStore,
    ttl: int,
    clock: Clock,
) -> RollbackBundleStore:
    return CachedRollbackBundleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RollbackBundleQuery:
    """Selects rollback bundles. Empty fields match all."""

    channel: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollbackBundle) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollbackBundle]) -> list[RollbackBundle]:
        matched: list[RollbackBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rollback_bundles(store: RollbackBundleStore, query: RollbackBundleQuery) -> list[RollbackBundle]:
    return query.apply(store.list())


@dataclass
class RollbackBundleView:
    """How screens and exports show a rollback bundle."""

    code: str
    name: str
    visible: str
    minimum: str
    threshold_text: str
    rate: str
    timezone: str
    duration_minutes: str
    contact_email: str
    channel_text: str
    status_label: str


def to_rollback_bundle_view(item: RollbackBundle) -> RollbackBundleView:
    return RollbackBundleView(
        code=truncate(item.code, 40),
        name=item.name,
        visible=f"{item.visible}",
        minimum=format(item.minimum, ".2f"),
        threshold_text=format(item.threshold, ".2f"),
        rate=format(item.rate, ".2f"),
        timezone=truncate(item.timezone, 80),
        duration_minutes=str(item.duration_minutes),
        contact_email=truncate(item.contact_email, 120),
        channel_text=item.channel,
        status_label=f"{item.status}".upper(),
    )


def to_rollback_bundle_views(items: list[RollbackBundle]) -> list[RollbackBundleView]:
    views: list[RollbackBundleView] = []
    for item in items:
        views.append(to_rollback_bundle_view(item))
    return views


def sum_rollback_bundle_view(view: RollbackBundleView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_threshold = float(view.threshold_text)
    parsed_rate = float(view.rate)
    return parsed_minimum + parsed_threshold + parsed_rate


@dataclass
class RollbackBundleReport:
    """Totals of rollback bundles by channel."""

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


def build_rollback_bundle_report(title: str, items: list[RollbackBundle], clock: Clock) -> RollbackBundleReport:
    groups: dict[str, list[RollbackBundle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollbackBundle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_value()), 2)
        counts[key] = len(members)
    return RollbackBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RollbackBundleManager:
    """Moves rollback bundles through their life cycle and keeps a journal of what it did."""

    store: RollbackBundleStore
    validator: RollbackBundleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rollback bundle {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollbackBundleStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rollback bundle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollbackBundleStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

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


def new_rollback_bundle_manager(store: RollbackBundleStore, clock: Clock) -> RollbackBundleManager:
    return RollbackBundleManager(
        store=store,
        validator=default_rollback_bundle_validator(),
        clock=clock,
        journal=[],
    )


def classify_rollback_bundle(score: float) -> str:
    """Names the band a rollback bundle score falls in."""
    if score < 58.6:
        return "medium"
    if score < 68.2:
        return "elevated"
    if score < 90.7:
        return "ok"
    return "watch"


def normalize_rollback_bundle_code(code: str) -> str:
    """Puts a rollback bundle code in its canonical RB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RB-"):
        return clean
    return f"RB-{clean.replace(' ', '-')}"
