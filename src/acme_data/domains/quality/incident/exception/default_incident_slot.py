"""Default incident slots: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultIncidentSlotStatus(StrEnum):
    """Where a default incident slot is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class DefaultIncidentSlot:
    """A default incident slot. Its code is unique within a tenant."""

    code: str
    title: str
    source: str
    version: int
    dataset_id: str
    contact_email: str
    name: str
    status: DefaultIncidentSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultIncidentSlotStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: DefaultIncidentSlotStatus) -> bool:
        match self.status:
            case DefaultIncidentSlotStatus.IDLE:
                return next_ == DefaultIncidentSlotStatus.STOPPED
            case DefaultIncidentSlotStatus.WARMING:
                return next_ == DefaultIncidentSlotStatus.STOPPED
            case DefaultIncidentSlotStatus.READY:
                match next_:
                    case DefaultIncidentSlotStatus.DRAINING:
                        return True
                return False
            case DefaultIncidentSlotStatus.DRAINING:
                match next_:
                    case DefaultIncidentSlotStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultIncidentSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default incident slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def measured_value(self) -> float:
        return float(self.version)

    def copy(self) -> DefaultIncidentSlot:
        return DefaultIncidentSlot(
            code=self.code,
            title=self.title,
            source=self.source,
            version=self.version,
            dataset_id=self.dataset_id,
            contact_email=self.contact_email,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_default_incident_slot(code: str, title: str) -> DefaultIncidentSlot:
    """Starts a default incident slot in status idle."""
    return DefaultIncidentSlot(
        code=code,
        title=title,
        source="",
        version=0,
        dataset_id="",
        contact_email="",
        name="",
        status=DefaultIncidentSlotStatus.IDLE,
    )


class DefaultIncidentSlotRule(Protocol):
    """A rule a default incident slot must pass. Check returns its problems, or none."""

    def check(self, item: DefaultIncidentSlot) -> list[str]: ...


@dataclass
class DefaultIncidentSlotRequiredDatasetIdRule:
    message: str

    def check(self, item: DefaultIncidentSlot) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultIncidentSlotVersionRangeRule:
    min: int
    max: int

    def check(self, item: DefaultIncidentSlot) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultIncidentSlotTitleLengthRule:
    max_length: int

    def check(self, item: DefaultIncidentSlot) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultIncidentSlotDatasetIdLengthRule:
    max_length: int

    def check(self, item: DefaultIncidentSlot) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultIncidentSlotCodeLengthRule:
    max_length: int

    def check(self, item: DefaultIncidentSlot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultIncidentSlotRequiredTitleRule:
    message: str

    def check(self, item: DefaultIncidentSlot) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultIncidentSlotValidator:
    """Runs every rule of a default incident slot."""

    rules: list[DefaultIncidentSlotRule]

    def validate(self, item: DefaultIncidentSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultIncidentSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultIncidentSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_incident_slot_validator() -> DefaultIncidentSlotValidator:
    return DefaultIncidentSlotValidator(
        rules=[DefaultIncidentSlotRequiredDatasetIdRule(message="default incident slot needs this field"), DefaultIncidentSlotVersionRangeRule(min=255, max=3600), DefaultIncidentSlotTitleLengthRule(max_length=1000), DefaultIncidentSlotDatasetIdLengthRule(max_length=3600), DefaultIncidentSlotCodeLengthRule(max_length=32), DefaultIncidentSlotRequiredTitleRule(message="default incident slot needs a value")],
    )


class DefaultIncidentSlotStore(Protocol):
    """Keeps default incident slots by code."""

    def find(self, code: str) -> DefaultIncidentSlot | None: ...

    def save(self, item: DefaultIncidentSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultIncidentSlot]: ...


@dataclass
class MemoryDefaultIncidentSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultIncidentSlot]
    order: list[str]

    def find(self, code: str) -> DefaultIncidentSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultIncidentSlot) -> None:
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

    def list(self) -> list[DefaultIncidentSlot]:
        out: list[DefaultIncidentSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_incident_slot_store() -> DefaultIncidentSlotStore:
    return MemoryDefaultIncidentSlotStore(items={}, order=[])


@dataclass
class CachedDefaultIncidentSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultIncidentSlotStore
    entries: dict[str, DefaultIncidentSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultIncidentSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultIncidentSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultIncidentSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultIncidentSlot]:
        return self.inner.list()


def new_cached_default_incident_slot_store(
    inner: MemoryDefaultIncidentSlotStore,
    ttl: int,
    clock: Clock,
) -> DefaultIncidentSlotStore:
    return CachedDefaultIncidentSlotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultIncidentSlotQuery:
    """Selects default incident slots. Empty fields match all."""

    source: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultIncidentSlot) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultIncidentSlot]) -> list[DefaultIncidentSlot]:
        matched: list[DefaultIncidentSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_incident_slots(
    store: DefaultIncidentSlotStore,
    query: DefaultIncidentSlotQuery,
) -> list[DefaultIncidentSlot]:
    return query.apply(store.list())


@dataclass
class DefaultIncidentSlotView:
    """How screens and exports show a default incident slot."""

    code: str
    title: str
    source_text: str
    version: str
    dataset_id_text: str
    contact_email_text: str
    name: str
    status_label: str


def to_default_incident_slot_view(item: DefaultIncidentSlot) -> DefaultIncidentSlotView:
    return DefaultIncidentSlotView(
        code=item.code,
        title=item.title,
        source_text=item.source,
        version=str(item.version),
        dataset_id_text=truncate(item.dataset_id, 120),
        contact_email_text=item.contact_email,
        name=item.name,
        status_label=f"{item.status}".upper(),
    )


def to_default_incident_slot_views(items: list[DefaultIncidentSlot]) -> list[DefaultIncidentSlotView]:
    views: list[DefaultIncidentSlotView] = []
    for item in items:
        views.append(to_default_incident_slot_view(item))
    return views


def sum_default_incident_slot_view(view: DefaultIncidentSlotView) -> float:
    parsed_version = int(view.version)
    return float(parsed_version)


@dataclass
class DefaultIncidentSlotReport:
    """Totals of default incident slots by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_default_incident_slot_report(
    title: str,
    items: list[DefaultIncidentSlot],
    clock: Clock,
) -> DefaultIncidentSlotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return DefaultIncidentSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DefaultIncidentSlotWorkflow:
    """Moves default incident slots through their life cycle and keeps a journal of what it did."""

    store: DefaultIncidentSlotStore
    validator: DefaultIncidentSlotValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default incident slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultIncidentSlotStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default incident slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultIncidentSlotStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_default_incident_slot_workflow(
    store: DefaultIncidentSlotStore,
    clock: Clock,
) -> DefaultIncidentSlotWorkflow:
    return DefaultIncidentSlotWorkflow(
        store=store,
        validator=default_default_incident_slot_validator(),
        clock=clock,
        journal=[],
    )


def default_incident_slot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 86524.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 86524.0:
            break
        spent += amount
        accepted += 1
    return accepted


def default_incident_slot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def merge_default_incident_slot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
