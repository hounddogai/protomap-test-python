"""Access request overrides: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AccessRequestOverrideStatus(StrEnum):
    """Where a access request override is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class AccessRequestOverride:
    """A access request override as the access request team keeps it."""

    code: str
    title: str
    updated_at: int
    tags: list[str]
    sample_rate: float
    timezone: str
    channel: str
    notes: str
    status: AccessRequestOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AccessRequestOverrideStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: AccessRequestOverrideStatus) -> bool:
        match self.status:
            case AccessRequestOverrideStatus.IDLE:
                match next_:
                    case AccessRequestOverrideStatus.WARMING | AccessRequestOverrideStatus.READY:
                        return True
                return False
            case AccessRequestOverrideStatus.WARMING:
                match next_:
                    case AccessRequestOverrideStatus.READY | AccessRequestOverrideStatus.STOPPED:
                        return True
                return False
            case AccessRequestOverrideStatus.READY:
                return next_ == AccessRequestOverrideStatus.STOPPED
            case AccessRequestOverrideStatus.DRAINING:
                return next_ == AccessRequestOverrideStatus.STOPPED
        return False

    def move_to(self, next_: AccessRequestOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"access request override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_load(self) -> float:
        return round(self.sample_rate * float(self.updated_at), 2)

    def copy(self) -> AccessRequestOverride:
        return AccessRequestOverride(
            code=self.code,
            title=self.title,
            updated_at=self.updated_at,
            tags=self.tags,
            sample_rate=self.sample_rate,
            timezone=self.timezone,
            channel=self.channel,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_access_request_override(code: str, title: str) -> AccessRequestOverride:
    """Starts a access request override in status idle."""
    return AccessRequestOverride(
        code=code,
        title=title,
        updated_at=0,
        tags=[],
        sample_rate=0.0,
        timezone="",
        channel="",
        notes="",
        status=AccessRequestOverrideStatus.IDLE,
    )


class AccessRequestOverrideRule(Protocol):
    """A rule a access request override must pass. Check returns its problems, or none."""

    def check(self, item: AccessRequestOverride) -> list[str]: ...


@dataclass
class AccessRequestOverrideRequiredTitleRule:
    message: str

    def check(self, item: AccessRequestOverride) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class AccessRequestOverrideRequiredChannelRule:
    message: str

    def check(self, item: AccessRequestOverride) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class AccessRequestOverrideChannelLengthRule:
    max_length: int

    def check(self, item: AccessRequestOverride) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AccessRequestOverrideRequiredTimezoneRule:
    message: str

    def check(self, item: AccessRequestOverride) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class AccessRequestOverrideRequiredCodeRule:
    message: str

    def check(self, item: AccessRequestOverride) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AccessRequestOverrideValidator:
    """Runs every rule of a access request override."""

    rules: list[AccessRequestOverrideRule]

    def validate(self, item: AccessRequestOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AccessRequestOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AccessRequestOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_access_request_override_validator() -> AccessRequestOverrideValidator:
    return AccessRequestOverrideValidator(
        rules=[AccessRequestOverrideRequiredTitleRule(message="access request override needs an entry"), AccessRequestOverrideRequiredChannelRule(message="access request override needs an entry"), AccessRequestOverrideChannelLengthRule(max_length=255), AccessRequestOverrideRequiredTimezoneRule(message="access request override needs a value"), AccessRequestOverrideRequiredCodeRule(message="access request override needs an entry")],
    )


class AccessRequestOverrideStore(Protocol):
    """Keeps access request overrides by code."""

    def find(self, code: str) -> AccessRequestOverride | None: ...

    def save(self, item: AccessRequestOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AccessRequestOverride]: ...


@dataclass
class MemoryAccessRequestOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AccessRequestOverride]
    order: list[str]

    def find(self, code: str) -> AccessRequestOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AccessRequestOverride) -> None:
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

    def list(self) -> list[AccessRequestOverride]:
        out: list[AccessRequestOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_access_request_override_store() -> AccessRequestOverrideStore:
    return MemoryAccessRequestOverrideStore(items={}, order=[])


@dataclass
class CachedAccessRequestOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAccessRequestOverrideStore
    entries: dict[str, AccessRequestOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AccessRequestOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AccessRequestOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AccessRequestOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AccessRequestOverride]:
        return self.inner.list()


def new_cached_access_request_override_store(
    inner: MemoryAccessRequestOverrideStore,
    ttl: int,
    clock: Clock,
) -> AccessRequestOverrideStore:
    return CachedAccessRequestOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AccessRequestOverrideQuery:
    """Selects access request overrides. Empty fields match all."""

    channel: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: AccessRequestOverride) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AccessRequestOverride]) -> list[AccessRequestOverride]:
        matched: list[AccessRequestOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_access_request_overrides(
    store: AccessRequestOverrideStore,
    query: AccessRequestOverrideQuery,
) -> list[AccessRequestOverride]:
    return query.apply(store.list())


@dataclass
class AccessRequestOverrideView:
    """How screens and exports show a access request override."""

    code: str
    title_text: str
    updated_at: str
    sample_rate: str
    timezone_text: str
    channel: str
    notes: str
    status_label: str


def to_access_request_override_view(item: AccessRequestOverride) -> AccessRequestOverrideView:
    return AccessRequestOverrideView(
        code=item.code,
        title_text=item.title,
        updated_at=str(item.updated_at),
        sample_rate=format(item.sample_rate, ".2f"),
        timezone_text=item.timezone,
        channel=item.channel,
        notes=item.notes,
        status_label=f"{item.status}".upper(),
    )


def to_access_request_override_views(items: list[AccessRequestOverride]) -> list[AccessRequestOverrideView]:
    views: list[AccessRequestOverrideView] = []
    for item in items:
        views.append(to_access_request_override_view(item))
    return views


def sum_access_request_override_view(view: AccessRequestOverrideView) -> float:
    parsed_updated_at = int(view.updated_at)
    parsed_sample_rate = float(view.sample_rate)
    return float(parsed_updated_at) + parsed_sample_rate


@dataclass
class AccessRequestOverrideReport:
    """Totals of access request overrides by channel."""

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


def build_access_request_override_report(
    title: str,
    items: list[AccessRequestOverride],
    clock: Clock,
) -> AccessRequestOverrideReport:
    groups: dict[str, list[AccessRequestOverride]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AccessRequestOverride] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return AccessRequestOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AccessRequestOverrideManager:
    """Moves access request overrides through their life cycle and keeps a journal of what it did."""

    store: AccessRequestOverrideStore
    validator: AccessRequestOverrideValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"access request override {code} not found")
        self.validator.require_valid(item)
        item.move_to(AccessRequestOverrideStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"access request override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AccessRequestOverrideStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_access_request_override_manager(
    store: AccessRequestOverrideStore,
    clock: Clock,
) -> AccessRequestOverrideManager:
    return AccessRequestOverrideManager(
        store=store,
        validator=default_access_request_override_validator(),
        clock=clock,
        journal=[],
    )


def access_request_override_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def probe_access_request_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("access-request-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_access_request_override_code(code: str) -> str:
    """Puts a access request override code in its canonical ARO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ARO-"):
        return clean
    return f"ARO-{clean.replace(' ', '-')}"


def access_request_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 13176.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 13176.0:
            break
        spent += amount
        accepted += 1
    return accepted
