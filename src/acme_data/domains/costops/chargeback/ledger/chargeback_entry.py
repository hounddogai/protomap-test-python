"""Chargeback entries: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ChargebackEntryStatus(StrEnum):
    """Where a chargeback entry is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ChargebackEntry:
    """A chargeback entry. Its code is unique within a tenant."""

    code: str
    label: str
    ratio: float
    timezone: str
    tags: list[str]
    window_days: int
    ceiling: float
    name: str
    summary: str
    score: float
    status: ChargebackEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ChargebackEntryStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ChargebackEntryStatus) -> bool:
        match self.status:
            case ChargebackEntryStatus.REQUESTED:
                return next_ == ChargebackEntryStatus.GRANTED or next_ == ChargebackEntryStatus.REVOKED
            case ChargebackEntryStatus.GRANTED:
                return next_ == ChargebackEntryStatus.REVOKED or next_ == ChargebackEntryStatus.EXPIRED
            case ChargebackEntryStatus.REVOKED:
                match next_:
                    case ChargebackEntryStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ChargebackEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"chargeback entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_value(self) -> float:
        return round(self.ratio - self.ceiling, 2)

    def copy(self) -> ChargebackEntry:
        return ChargebackEntry(
            code=self.code,
            label=self.label,
            ratio=self.ratio,
            timezone=self.timezone,
            tags=self.tags,
            window_days=self.window_days,
            ceiling=self.ceiling,
            name=self.name,
            summary=self.summary,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_chargeback_entry(code: str, label: str) -> ChargebackEntry:
    """Starts a chargeback entry in status requested."""
    return ChargebackEntry(
        code=code,
        label=label,
        ratio=0.0,
        timezone="",
        tags=[],
        window_days=0,
        ceiling=0.0,
        name="",
        summary="",
        score=0.0,
        status=ChargebackEntryStatus.REQUESTED,
    )


class ChargebackEntryRule(Protocol):
    """A rule a chargeback entry must pass. Check returns its problems, or none."""

    def check(self, item: ChargebackEntry) -> list[str]: ...


@dataclass
class ChargebackEntryRequiredTimezoneRule:
    message: str

    def check(self, item: ChargebackEntry) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class ChargebackEntryNameLengthRule:
    max_length: int

    def check(self, item: ChargebackEntry) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ChargebackEntryRequiredNameRule:
    message: str

    def check(self, item: ChargebackEntry) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ChargebackEntryCodePrefixRule:
    prefix: str

    def check(self, item: ChargebackEntry) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ChargebackEntryLabelLengthRule:
    max_length: int

    def check(self, item: ChargebackEntry) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ChargebackEntryValidator:
    """Runs every rule of a chargeback entry."""

    rules: list[ChargebackEntryRule]

    def validate(self, item: ChargebackEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ChargebackEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ChargebackEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_chargeback_entry_validator() -> ChargebackEntryValidator:
    return ChargebackEntryValidator(
        rules=[ChargebackEntryRequiredTimezoneRule(message="chargeback entry needs an entry"), ChargebackEntryNameLengthRule(max_length=86400), ChargebackEntryRequiredNameRule(message="chargeback entry needs this field"), ChargebackEntryCodePrefixRule(prefix="X"), ChargebackEntryLabelLengthRule(max_length=86400)],
    )


class ChargebackEntryStore(Protocol):
    """Keeps chargeback entries by code."""

    def find(self, code: str) -> ChargebackEntry | None: ...

    def save(self, item: ChargebackEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ChargebackEntry]: ...


@dataclass
class MemoryChargebackEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ChargebackEntry]
    order: list[str]

    def find(self, code: str) -> ChargebackEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ChargebackEntry) -> None:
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

    def list(self) -> list[ChargebackEntry]:
        out: list[ChargebackEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_chargeback_entry_store() -> ChargebackEntryStore:
    return MemoryChargebackEntryStore(items={}, order=[])


@dataclass
class CachedChargebackEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryChargebackEntryStore
    entries: dict[str, ChargebackEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ChargebackEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ChargebackEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ChargebackEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ChargebackEntry]:
        return self.inner.list()


def new_cached_chargeback_entry_store(
    inner: MemoryChargebackEntryStore,
    ttl: int,
    clock: Clock,
) -> ChargebackEntryStore:
    return CachedChargebackEntryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ChargebackEntryQuery:
    """Selects chargeback entries. Empty fields match all."""

    label: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: ChargebackEntry) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ChargebackEntry]) -> list[ChargebackEntry]:
        matched: list[ChargebackEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_chargeback_entries(store: ChargebackEntryStore, query: ChargebackEntryQuery) -> list[ChargebackEntry]:
    return query.apply(store.list())


class ChargebackEntryStep(Protocol):
    """One step of the chargeback entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ChargebackEntry, value: float) -> float: ...


@dataclass
class PercentChargebackEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ChargebackEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapChargebackEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ChargebackEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedChargebackEntryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ChargebackEntry, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ChargebackEntryEngine:
    """Runs the chargeback entry steps in order and keeps a trace of each."""

    steps: list[ChargebackEntryStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ChargebackEntry) -> float:
        current = item.adjusted_value()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ChargebackEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_chargeback_entry_engine(flags: Registry) -> ChargebackEntryEngine:
    return ChargebackEntryEngine(
        steps=[PercentChargebackEntryAdjuster(percent=10.8), CapChargebackEntryAdjuster(cap=45415.0), FlaggedChargebackEntryAdjuster(flags=flags, flag="chargeback-entry-default", percent=-8.3)],
        trace=[],
        floor=0.9,
        ceiling=36510.0,
    )


@dataclass
class ChargebackEntryView:
    """How screens and exports show a chargeback entry."""

    code: str
    label: str
    ratio: str
    timezone: str
    window_days_text: str
    ceiling: str
    name: str
    summary: str
    score: str
    status_label: str


def to_chargeback_entry_view(item: ChargebackEntry) -> ChargebackEntryView:
    return ChargebackEntryView(
        code=item.code,
        label=truncate(item.label, 64),
        ratio=format(item.ratio, ".2f"),
        timezone=truncate(item.timezone, 40),
        window_days_text=str(item.window_days),
        ceiling=format(item.ceiling, ".2f"),
        name=item.name,
        summary=item.summary,
        score=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_chargeback_entry_views(items: list[ChargebackEntry]) -> list[ChargebackEntryView]:
    views: list[ChargebackEntryView] = []
    for item in items:
        views.append(to_chargeback_entry_view(item))
    return views


def sum_chargeback_entry_view(view: ChargebackEntryView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_window_days = int(view.window_days_text)
    parsed_ceiling = float(view.ceiling)
    return parsed_ratio + float(parsed_window_days) + parsed_ceiling


@dataclass
class ChargebackEntryReport:
    """Totals of chargeback entries by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_chargeback_entry_report(title: str, items: list[ChargebackEntry], clock: Clock) -> ChargebackEntryReport:
    groups: dict[str, list[ChargebackEntry]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ChargebackEntry] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_value()), 2)
        counts[key] = len(members)
    return ChargebackEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ChargebackEntryDesk:
    """Moves chargeback entries through their life cycle and keeps a journal of what it did."""

    store: ChargebackEntryStore
    validator: ChargebackEntryValidator
    clock: Clock
    journal: list[str]
    engine: ChargebackEntryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"chargeback entry {code} not found")
        self.validator.require_valid(item)
        item.move_to(ChargebackEntryStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"chargeback entry {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ChargebackEntryStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"chargeback entry {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_chargeback_entry_desk(store: ChargebackEntryStore, clock: Clock, flags: Registry) -> ChargebackEntryDesk:
    return ChargebackEntryDesk(
        store=store,
        validator=default_chargeback_entry_validator(),
        clock=clock,
        journal=[],
        engine=default_chargeback_entry_engine(flags),
    )


def chargeback_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.96
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_chargeback_entry_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def chargeback_entry_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_chargeback_entry(score: float) -> str:
    """Names the band a chargeback entry score falls in."""
    if score < 3.0:
        return "critical"
    if score < 17.5:
        return "minimal"
    if score < 56.3:
        return "low"
    if score < 58.2:
        return "ok"
    return "medium"
