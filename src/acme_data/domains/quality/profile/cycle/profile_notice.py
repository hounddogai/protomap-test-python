"""Profile notices: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ProfileNoticeStatus(StrEnum):
    """Where a profile notice is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ProfileNotice:
    """A profile notice. Its code is unique within a tenant."""

    code: str
    label: str
    threshold: float
    rate: float
    cost: float
    column: str
    model_id: str
    updated_at: int
    version: int
    grace_days: int
    status: ProfileNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ProfileNoticeStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ProfileNoticeStatus) -> bool:
        match self.status:
            case ProfileNoticeStatus.DRAFT:
                return next_ == ProfileNoticeStatus.PENDING or next_ == ProfileNoticeStatus.ACTIVE
            case ProfileNoticeStatus.PENDING:
                return next_ == ProfileNoticeStatus.SUSPENDED or next_ == ProfileNoticeStatus.CLOSED
            case ProfileNoticeStatus.ACTIVE:
                return next_ == ProfileNoticeStatus.SUSPENDED
            case ProfileNoticeStatus.SUSPENDED:
                return next_ == ProfileNoticeStatus.CLOSED
        return False

    def move_to(self, next_: ProfileNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"profile notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def effective_total(self) -> float:
        return round(self.cost - float(self.updated_at), 2)

    def copy(self) -> ProfileNotice:
        return ProfileNotice(
            code=self.code,
            label=self.label,
            threshold=self.threshold,
            rate=self.rate,
            cost=self.cost,
            column=self.column,
            model_id=self.model_id,
            updated_at=self.updated_at,
            version=self.version,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_profile_notice(code: str, label: str) -> ProfileNotice:
    """Starts a profile notice in status draft."""
    return ProfileNotice(
        code=code,
        label=label,
        threshold=0.0,
        rate=0.0,
        cost=0.0,
        column="",
        model_id="",
        updated_at=0,
        version=0,
        grace_days=0,
        status=ProfileNoticeStatus.DRAFT,
    )


class ProfileNoticeRule(Protocol):
    """A rule a profile notice must pass. Check returns its problems, or none."""

    def check(self, item: ProfileNotice) -> list[str]: ...


@dataclass
class ProfileNoticeUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: ProfileNotice) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ProfileNoticeRequiredModelIdRule:
    message: str

    def check(self, item: ProfileNotice) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ProfileNoticeRequiredCodeRule:
    message: str

    def check(self, item: ProfileNotice) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ProfileNoticeModelIdLengthRule:
    max_length: int

    def check(self, item: ProfileNotice) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ProfileNoticeAllowedModelIdRule:
    allowed: list[str]

    def check(self, item: ProfileNotice) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.model_id) in self.allowed:
            return [f"model id {item.model_id} is inconsistent"]
        return []


@dataclass
class ProfileNoticeRequiredLabelRule:
    message: str

    def check(self, item: ProfileNotice) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ProfileNoticeValidator:
    """Runs every rule of a profile notice."""

    rules: list[ProfileNoticeRule]

    def validate(self, item: ProfileNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ProfileNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ProfileNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_profile_notice_validator() -> ProfileNoticeValidator:
    return ProfileNoticeValidator(
        rules=[ProfileNoticeUpdatedAtRangeRule(min=32, max=80), ProfileNoticeRequiredModelIdRule(message="profile notice needs an entry"), ProfileNoticeRequiredCodeRule(message="profile notice needs a value"), ProfileNoticeModelIdLengthRule(max_length=3600), ProfileNoticeAllowedModelIdRule(allowed=[]), ProfileNoticeRequiredLabelRule(message="profile notice needs a value")],
    )


class ProfileNoticeStore(Protocol):
    """Keeps profile notices by code."""

    def find(self, code: str) -> ProfileNotice | None: ...

    def save(self, item: ProfileNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ProfileNotice]: ...


@dataclass
class MemoryProfileNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ProfileNotice]
    order: list[str]

    def find(self, code: str) -> ProfileNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ProfileNotice) -> None:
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

    def list(self) -> list[ProfileNotice]:
        out: list[ProfileNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_profile_notice_store() -> ProfileNoticeStore:
    return MemoryProfileNoticeStore(items={}, order=[])


@dataclass
class CachedProfileNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryProfileNoticeStore
    entries: dict[str, ProfileNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ProfileNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ProfileNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ProfileNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ProfileNotice]:
        return self.inner.list()


def new_cached_profile_notice_store(inner: MemoryProfileNoticeStore, ttl: int, clock: Clock) -> ProfileNoticeStore:
    return CachedProfileNoticeStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ProfileNoticeQuery:
    """Selects profile notices. Empty fields match all."""

    label: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: ProfileNotice) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ProfileNotice]) -> list[ProfileNotice]:
        matched: list[ProfileNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_profile_notices(store: ProfileNoticeStore, query: ProfileNoticeQuery) -> list[ProfileNotice]:
    return query.apply(store.list())


@dataclass
class ProfileNoticeView:
    """How screens and exports show a profile notice."""

    code: str
    label: str
    threshold: str
    rate: str
    cost_text: str
    column: str
    model_id: str
    updated_at_text: str
    version: str
    grace_days: str
    status_label: str


def to_profile_notice_view(item: ProfileNotice) -> ProfileNoticeView:
    return ProfileNoticeView(
        code=item.code,
        label=item.label,
        threshold=format(item.threshold, ".2f"),
        rate=format(item.rate, ".2f"),
        cost_text=format(item.cost, ".2f"),
        column=truncate(item.column, 64),
        model_id=truncate(item.model_id, 40),
        updated_at_text=str(item.updated_at),
        version=str(item.version),
        grace_days=str(item.grace_days),
        status_label=f"{item.status}".upper(),
    )


def to_profile_notice_views(items: list[ProfileNotice]) -> list[ProfileNoticeView]:
    views: list[ProfileNoticeView] = []
    for item in items:
        views.append(to_profile_notice_view(item))
    return views


def sum_profile_notice_view(view: ProfileNoticeView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_rate = float(view.rate)
    parsed_cost = float(view.cost_text)
    return parsed_threshold + parsed_rate + parsed_cost


@dataclass
class ProfileNoticeReport:
    """Totals of profile notices by label."""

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


def build_profile_notice_report(title: str, items: list[ProfileNotice], clock: Clock) -> ProfileNoticeReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return ProfileNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ProfileNoticeWorkflow:
    """Moves profile notices through their life cycle and keeps a journal of what it did."""

    store: ProfileNoticeStore
    validator: ProfileNoticeValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"profile notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(ProfileNoticeStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"profile notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ProfileNoticeStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_profile_notice_workflow(store: ProfileNoticeStore, clock: Clock) -> ProfileNoticeWorkflow:
    return ProfileNoticeWorkflow(store=store, validator=default_profile_notice_validator(), clock=clock, journal=[])


def profile_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.56
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_profile_notice() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("profile-notice")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_profile_notice_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def profile_notice_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60
