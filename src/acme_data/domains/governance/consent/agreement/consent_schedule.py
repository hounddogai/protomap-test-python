"""Consent schedules: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ConsentScheduleStatus(StrEnum):
    """Where a consent schedule is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ConsentSchedule:
    """A consent schedule as the consent team keeps it."""

    code: str
    label: str
    ratio: float
    job_id: str
    margin: float
    expires_at: int
    status: ConsentScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsentScheduleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ConsentScheduleStatus) -> bool:
        match self.status:
            case ConsentScheduleStatus.IDLE:
                match next_:
                    case ConsentScheduleStatus.DRAINING | ConsentScheduleStatus.STOPPED:
                        return True
                return False
            case ConsentScheduleStatus.WARMING:
                match next_:
                    case ConsentScheduleStatus.STOPPED:
                        return True
                return False
            case ConsentScheduleStatus.READY:
                match next_:
                    case ConsentScheduleStatus.STOPPED:
                        return True
                return False
            case ConsentScheduleStatus.DRAINING:
                return next_ == ConsentScheduleStatus.STOPPED
        return False

    def move_to(self, next_: ConsentScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consent schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def effective_total(self) -> float:
        return round(self.margin * self.ratio, 2)

    def copy(self) -> ConsentSchedule:
        return ConsentSchedule(
            code=self.code,
            label=self.label,
            ratio=self.ratio,
            job_id=self.job_id,
            margin=self.margin,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_consent_schedule(code: str, label: str) -> ConsentSchedule:
    """Starts a consent schedule in status idle."""
    return ConsentSchedule(
        code=code,
        label=label,
        ratio=0.0,
        job_id="",
        margin=0.0,
        expires_at=0,
        status=ConsentScheduleStatus.IDLE,
    )


class ConsentScheduleRule(Protocol):
    """A rule a consent schedule must pass. Check returns its problems, or none."""

    def check(self, item: ConsentSchedule) -> list[str]: ...


@dataclass
class ConsentScheduleAllowedLabelRule:
    allowed: list[str]

    def check(self, item: ConsentSchedule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is above maximum"]
        return []


@dataclass
class ConsentScheduleMarginRangeRule:
    min: float
    max: float

    def check(self, item: ConsentSchedule) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ConsentScheduleJobIdLengthRule:
    max_length: int

    def check(self, item: ConsentSchedule) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsentScheduleCodeLengthRule:
    max_length: int

    def check(self, item: ConsentSchedule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsentScheduleRequiredCodeRule:
    message: str

    def check(self, item: ConsentSchedule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsentScheduleValidator:
    """Runs every rule of a consent schedule."""

    rules: list[ConsentScheduleRule]

    def validate(self, item: ConsentSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConsentSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsentSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consent_schedule_validator() -> ConsentScheduleValidator:
    return ConsentScheduleValidator(
        rules=[ConsentScheduleAllowedLabelRule(allowed=["legacy"]), ConsentScheduleMarginRangeRule(min=1.9, max=3537.0), ConsentScheduleJobIdLengthRule(max_length=80), ConsentScheduleCodeLengthRule(max_length=1000), ConsentScheduleRequiredCodeRule(message="consent schedule needs this field")],
    )


class ConsentScheduleStore(Protocol):
    """Keeps consent schedules by code."""

    def find(self, code: str) -> ConsentSchedule | None: ...

    def save(self, item: ConsentSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsentSchedule]: ...


@dataclass
class MemoryConsentScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsentSchedule]
    order: list[str]

    def find(self, code: str) -> ConsentSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsentSchedule) -> None:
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

    def list(self) -> list[ConsentSchedule]:
        out: list[ConsentSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consent_schedule_store() -> ConsentScheduleStore:
    return MemoryConsentScheduleStore(items={}, order=[])


@dataclass
class CachedConsentScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsentScheduleStore
    entries: dict[str, ConsentSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsentSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsentSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsentSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsentSchedule]:
        return self.inner.list()


def new_cached_consent_schedule_store(
    inner: MemoryConsentScheduleStore,
    ttl: int,
    clock: Clock,
) -> ConsentScheduleStore:
    return CachedConsentScheduleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConsentScheduleQuery:
    """Selects consent schedules. Empty fields match all."""

    label: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConsentSchedule) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsentSchedule]) -> list[ConsentSchedule]:
        matched: list[ConsentSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consent_schedules(store: ConsentScheduleStore, query: ConsentScheduleQuery) -> list[ConsentSchedule]:
    return query.apply(store.list())


@dataclass
class ConsentScheduleView:
    """How screens and exports show a consent schedule."""

    code_text: str
    label_text: str
    ratio: str
    job_id: str
    margin: str
    expires_at: str
    status_label: str


def to_consent_schedule_view(item: ConsentSchedule) -> ConsentScheduleView:
    return ConsentScheduleView(
        code_text=item.code,
        label_text=item.label,
        ratio=format(item.ratio, ".2f"),
        job_id=truncate(item.job_id, 80),
        margin=format(item.margin, ".2f"),
        expires_at=str(item.expires_at),
        status_label=f"{item.status}".upper(),
    )


def to_consent_schedule_views(items: list[ConsentSchedule]) -> list[ConsentScheduleView]:
    views: list[ConsentScheduleView] = []
    for item in items:
        views.append(to_consent_schedule_view(item))
    return views


def sum_consent_schedule_view(view: ConsentScheduleView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_margin = float(view.margin)
    parsed_expires_at = int(view.expires_at)
    return parsed_ratio + parsed_margin + float(parsed_expires_at)


@dataclass
class ConsentScheduleReport:
    """Totals of consent schedules by label."""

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


def build_consent_schedule_report(title: str, items: list[ConsentSchedule], clock: Clock) -> ConsentScheduleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return ConsentScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ConsentScheduleDesk:
    """Moves consent schedules through their life cycle and keeps a journal of what it did."""

    store: ConsentScheduleStore
    validator: ConsentScheduleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consent schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(ConsentScheduleStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consent schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ConsentScheduleStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_consent_schedule_desk(store: ConsentScheduleStore, clock: Clock) -> ConsentScheduleDesk:
    return ConsentScheduleDesk(store=store, validator=default_consent_schedule_validator(), clock=clock, journal=[])


def probe_consent_schedule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("consent-schedule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def consent_schedule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.41
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
