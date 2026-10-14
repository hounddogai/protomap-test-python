"""Lenient retention schedules: the record, its validation rules, stores, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.retention.profile.global_retention_cycle import GlobalRetentionCycle
from acme_data.domains.governance.retention.profile.primary_retention_window import primary_retention_window_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LenientRetentionScheduleStatus(StrEnum):
    """Where a lenient retention schedule is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LenientRetentionSchedule:
    """A lenient retention schedule. Its code is unique within a tenant."""

    code: str
    title: str
    ceiling: float
    bytes_scanned: int
    segment: str
    timezone: str
    status: LenientRetentionScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientRetentionScheduleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LenientRetentionScheduleStatus) -> bool:
        match self.status:
            case LenientRetentionScheduleStatus.PROPOSED:
                return next_ == LenientRetentionScheduleStatus.WITHDRAWN
            case LenientRetentionScheduleStatus.APPROVED:
                return next_ == LenientRetentionScheduleStatus.REJECTED or next_ == LenientRetentionScheduleStatus.WITHDRAWN
            case LenientRetentionScheduleStatus.REJECTED:
                match next_:
                    case LenientRetentionScheduleStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: LenientRetentionScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient retention schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_total(self) -> float:
        return round(self.ceiling + float(self.bytes_scanned), 2)

    def copy(self) -> LenientRetentionSchedule:
        return LenientRetentionSchedule(
            code=self.code,
            title=self.title,
            ceiling=self.ceiling,
            bytes_scanned=self.bytes_scanned,
            segment=self.segment,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_lenient_retention_schedule(code: str, title: str) -> LenientRetentionSchedule:
    """Starts a lenient retention schedule in status proposed."""
    return LenientRetentionSchedule(
        code=code,
        title=title,
        ceiling=0.0,
        bytes_scanned=0,
        segment="",
        timezone="",
        status=LenientRetentionScheduleStatus.PROPOSED,
    )


class LenientRetentionScheduleRule(Protocol):
    """A rule a lenient retention schedule must pass. Check returns its problems, or none."""

    def check(self, item: LenientRetentionSchedule) -> list[str]: ...


@dataclass
class LenientRetentionScheduleTitleLengthRule:
    max_length: int

    def check(self, item: LenientRetentionSchedule) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientRetentionScheduleCodePrefixRule:
    prefix: str

    def check(self, item: LenientRetentionSchedule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientRetentionScheduleCodeLengthRule:
    max_length: int

    def check(self, item: LenientRetentionSchedule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientRetentionScheduleValidator:
    """Runs every rule of a lenient retention schedule."""

    rules: list[LenientRetentionScheduleRule]

    def validate(self, item: LenientRetentionSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientRetentionSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientRetentionSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_retention_schedule_validator() -> LenientRetentionScheduleValidator:
    return LenientRetentionScheduleValidator(
        rules=[LenientRetentionScheduleTitleLengthRule(max_length=255), LenientRetentionScheduleCodePrefixRule(prefix="OPS"), LenientRetentionScheduleCodeLengthRule(max_length=1000)],
    )


class LenientRetentionScheduleStore(Protocol):
    """Keeps lenient retention schedules by code."""

    def find(self, code: str) -> LenientRetentionSchedule | None: ...

    def save(self, item: LenientRetentionSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientRetentionSchedule]: ...


@dataclass
class MemoryLenientRetentionScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientRetentionSchedule]
    order: list[str]

    def find(self, code: str) -> LenientRetentionSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientRetentionSchedule) -> None:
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

    def list(self) -> list[LenientRetentionSchedule]:
        out: list[LenientRetentionSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_retention_schedule_store() -> LenientRetentionScheduleStore:
    return MemoryLenientRetentionScheduleStore(items={}, order=[])


@dataclass
class CachedLenientRetentionScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientRetentionScheduleStore
    entries: dict[str, LenientRetentionSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientRetentionSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientRetentionSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientRetentionSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientRetentionSchedule]:
        return self.inner.list()


def new_cached_lenient_retention_schedule_store(
    inner: MemoryLenientRetentionScheduleStore,
    ttl: int,
    clock: Clock,
) -> LenientRetentionScheduleStore:
    return CachedLenientRetentionScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientRetentionScheduleQuery:
    """Selects lenient retention schedules. Empty fields match all."""

    segment: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientRetentionSchedule) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientRetentionSchedule]) -> list[LenientRetentionSchedule]:
        matched: list[LenientRetentionSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_retention_schedules(
    store: LenientRetentionScheduleStore,
    query: LenientRetentionScheduleQuery,
) -> list[LenientRetentionSchedule]:
    return query.apply(store.list())


@dataclass
class LenientRetentionScheduleView:
    """How screens and exports show a lenient retention schedule."""

    code: str
    title: str
    ceiling_text: str
    bytes_scanned: str
    segment_text: str
    timezone_text: str
    status_label: str


def to_lenient_retention_schedule_view(item: LenientRetentionSchedule) -> LenientRetentionScheduleView:
    return LenientRetentionScheduleView(
        code=item.code,
        title=item.title,
        ceiling_text=format(item.ceiling, ".2f"),
        bytes_scanned=str(item.bytes_scanned),
        segment_text=item.segment,
        timezone_text=item.timezone,
        status_label=f"{item.status}".upper(),
    )


def to_lenient_retention_schedule_views(
    items: list[LenientRetentionSchedule],
) -> list[LenientRetentionScheduleView]:
    views: list[LenientRetentionScheduleView] = []
    for item in items:
        views.append(to_lenient_retention_schedule_view(item))
    return views


def sum_lenient_retention_schedule_view(view: LenientRetentionScheduleView) -> float:
    parsed_ceiling = float(view.ceiling_text)
    parsed_bytes_scanned = int(view.bytes_scanned)
    return parsed_ceiling + float(parsed_bytes_scanned)


@dataclass
class LenientRetentionScheduleService:
    """Moves lenient retention schedules through their life cycle and keeps a journal of what it did."""

    store: LenientRetentionScheduleStore
    validator: LenientRetentionScheduleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient retention schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientRetentionScheduleStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient retention schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientRetentionScheduleStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_lenient_retention_schedule_service(
    store: LenientRetentionScheduleStore,
    clock: Clock,
) -> LenientRetentionScheduleService:
    return LenientRetentionScheduleService(
        store=store,
        validator=default_lenient_retention_schedule_validator(),
        clock=clock,
        journal=[],
    )


def normalize_lenient_retention_schedule_code(code: str) -> str:
    """Puts a lenient retention schedule code in its canonical LRS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LRS-"):
        return clean
    return f"LRS-{clean.replace(' ', '-')}"


def probe_lenient_retention_schedule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-retention-schedule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def lenient_retention_schedule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.7
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_lenient_retention_schedule(score: float) -> str:
    """Names the band a lenient retention schedule score falls in."""
    if score < 33.9:
        return "elevated"
    if score < 39.5:
        return "minimal"
    if score < 39.6:
        return "watch"
    if score < 93.2:
        return "medium"
    return "ok"


def summarize_global_retention_cycles_for_schedule(items: list[GlobalRetentionCycle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_lenient_retention_schedules_from_cycle(
    items: list[GlobalRetentionCycle],
) -> list[LenientRetentionSchedule]:
    out: list[LenientRetentionSchedule] = []
    for item in items:
        derived = new_lenient_retention_schedule(item.code + "-plan", item.label())
        out.append(derived)
    return out


def compute_lenient_retention_schedule(item: LenientRetentionSchedule) -> float:
    return primary_retention_window_weight(8, True)
