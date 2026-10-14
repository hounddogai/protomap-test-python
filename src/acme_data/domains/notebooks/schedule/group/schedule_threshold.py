"""Schedule thresholds: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduleThresholdStatus(StrEnum):
    """Where a schedule threshold is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ScheduleThreshold:
    """A schedule threshold. Its code is unique within a tenant."""

    code: str
    label: str
    minimum: float
    dataset_id: str
    segment: str
    contact_email: str
    revision: int
    sequence: int
    floor_value: float
    tags: list[str]
    status: ScheduleThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduleThresholdStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ScheduleThresholdStatus) -> bool:
        match self.status:
            case ScheduleThresholdStatus.NEW:
                return next_ == ScheduleThresholdStatus.QUEUED or next_ == ScheduleThresholdStatus.RUNNING
            case ScheduleThresholdStatus.QUEUED:
                match next_:
                    case ScheduleThresholdStatus.DONE:
                        return True
                return False
            case ScheduleThresholdStatus.RUNNING:
                match next_:
                    case ScheduleThresholdStatus.DONE | ScheduleThresholdStatus.FAILED:
                        return True
                return False
            case ScheduleThresholdStatus.DONE:
                match next_:
                    case ScheduleThresholdStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduleThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schedule threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{'schedule threshold'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_load(self) -> float:
        return round(float(self.sequence) - float(self.revision), 2)

    def copy(self) -> ScheduleThreshold:
        return ScheduleThreshold(
            code=self.code,
            label=self.label,
            minimum=self.minimum,
            dataset_id=self.dataset_id,
            segment=self.segment,
            contact_email=self.contact_email,
            revision=self.revision,
            sequence=self.sequence,
            floor_value=self.floor_value,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_schedule_threshold(code: str, label: str) -> ScheduleThreshold:
    """Starts a schedule threshold in status new."""
    return ScheduleThreshold(
        code=code,
        label=label,
        minimum=0.0,
        dataset_id="",
        segment="",
        contact_email="",
        revision=0,
        sequence=0,
        floor_value=0.0,
        tags=[],
        status=ScheduleThresholdStatus.NEW,
    )


class ScheduleThresholdRule(Protocol):
    """A rule a schedule threshold must pass. Check returns its problems, or none."""

    def check(self, item: ScheduleThreshold) -> list[str]: ...


@dataclass
class ScheduleThresholdRequiredCodeRule:
    message: str

    def check(self, item: ScheduleThreshold) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduleThresholdCodeLengthRule:
    max_length: int

    def check(self, item: ScheduleThreshold) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduleThresholdRequiredDatasetIdRule:
    message: str

    def check(self, item: ScheduleThreshold) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduleThresholdLabelLengthRule:
    max_length: int

    def check(self, item: ScheduleThreshold) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduleThresholdRevisionRangeRule:
    min: int
    max: int

    def check(self, item: ScheduleThreshold) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduleThresholdValidator:
    """Runs every rule of a schedule threshold."""

    rules: list[ScheduleThresholdRule]

    def validate(self, item: ScheduleThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduleThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduleThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schedule_threshold_validator() -> ScheduleThresholdValidator:
    return ScheduleThresholdValidator(
        rules=[ScheduleThresholdRequiredCodeRule(message="schedule threshold needs this field"), ScheduleThresholdCodeLengthRule(max_length=1000), ScheduleThresholdRequiredDatasetIdRule(message="schedule threshold needs this field"), ScheduleThresholdLabelLengthRule(max_length=86400), ScheduleThresholdRevisionRangeRule(min=255, max=1000)],
    )


class ScheduleThresholdStore(Protocol):
    """Keeps schedule thresholds by code."""

    def find(self, code: str) -> ScheduleThreshold | None: ...

    def save(self, item: ScheduleThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduleThreshold]: ...


@dataclass
class MemoryScheduleThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduleThreshold]
    order: list[str]

    def find(self, code: str) -> ScheduleThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduleThreshold) -> None:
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

    def list(self) -> list[ScheduleThreshold]:
        out: list[ScheduleThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schedule_threshold_store() -> ScheduleThresholdStore:
    return MemoryScheduleThresholdStore(items={}, order=[])


@dataclass
class CachedScheduleThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduleThresholdStore
    entries: dict[str, ScheduleThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduleThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduleThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduleThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduleThreshold]:
        return self.inner.list()


def new_cached_schedule_threshold_store(
    inner: MemoryScheduleThresholdStore,
    ttl: int,
    clock: Clock,
) -> ScheduleThresholdStore:
    return CachedScheduleThresholdStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ScheduleThresholdQuery:
    """Selects schedule thresholds. Empty fields match all."""

    segment: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduleThreshold) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduleThreshold]) -> list[ScheduleThreshold]:
        matched: list[ScheduleThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schedule_thresholds(
    store: ScheduleThresholdStore,
    query: ScheduleThresholdQuery,
) -> list[ScheduleThreshold]:
    return query.apply(store.list())


@dataclass
class ScheduleThresholdView:
    """How screens and exports show a schedule threshold."""

    code: str
    label_text: str
    minimum: str
    dataset_id: str
    segment: str
    contact_email: str
    revision_text: str
    sequence: str
    floor_value: str
    status_label: str


def to_schedule_threshold_view(item: ScheduleThreshold) -> ScheduleThresholdView:
    return ScheduleThresholdView(
        code=item.code,
        label_text=item.label,
        minimum=format(item.minimum, ".2f"),
        dataset_id=item.dataset_id,
        segment=item.segment,
        contact_email=item.contact_email,
        revision_text=str(item.revision),
        sequence=str(item.sequence),
        floor_value=format(item.floor_value, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_schedule_threshold_views(items: list[ScheduleThreshold]) -> list[ScheduleThresholdView]:
    views: list[ScheduleThresholdView] = []
    for item in items:
        views.append(to_schedule_threshold_view(item))
    return views


def sum_schedule_threshold_view(view: ScheduleThresholdView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_revision = int(view.revision_text)
    parsed_sequence = int(view.sequence)
    return parsed_minimum + float(parsed_revision) + float(parsed_sequence)


@dataclass
class ScheduleThresholdReport:
    """Totals of schedule thresholds by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_schedule_threshold_report(
    title: str,
    items: list[ScheduleThreshold],
    clock: Clock,
) -> ScheduleThresholdReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_load()
        counts[key] = counts.get(key, 0) + 1
    return ScheduleThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ScheduleThresholdCoordinator:
    """Moves schedule thresholds through their life cycle and keeps a journal of what it did."""

    store: ScheduleThresholdStore
    validator: ScheduleThresholdValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schedule threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduleThresholdStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schedule threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduleThresholdStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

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


def new_schedule_threshold_coordinator(store: ScheduleThresholdStore, clock: Clock) -> ScheduleThresholdCoordinator:
    return ScheduleThresholdCoordinator(
        store=store,
        validator=default_schedule_threshold_validator(),
        clock=clock,
        journal=[],
    )


def schedule_threshold_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 79805.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 79805.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_schedule_threshold() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("schedule-threshold")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_schedule_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
