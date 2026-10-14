"""Rolling consumer lag exceptions: the record, its validation rules, stores, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RollingConsumerLagExceptionStatus(StrEnum):
    """Where a rolling consumer lag exception is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RollingConsumerLagException:
    """A rolling consumer lag exception as the consumer lag team keeps it."""

    code: str
    name: str
    expires_at: int
    tags: list[str]
    ratio: float
    sample_rate: float
    priority: int
    margin: float
    grace_days: int
    owner_id: str
    weight: float
    status: RollingConsumerLagExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingConsumerLagExceptionStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RollingConsumerLagExceptionStatus) -> bool:
        match self.status:
            case RollingConsumerLagExceptionStatus.PROPOSED:
                match next_:
                    case RollingConsumerLagExceptionStatus.APPROVED | RollingConsumerLagExceptionStatus.WITHDRAWN:
                        return True
                return False
            case RollingConsumerLagExceptionStatus.APPROVED:
                match next_:
                    case RollingConsumerLagExceptionStatus.REJECTED | RollingConsumerLagExceptionStatus.WITHDRAWN:
                        return True
                return False
            case RollingConsumerLagExceptionStatus.REJECTED:
                match next_:
                    case RollingConsumerLagExceptionStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: RollingConsumerLagExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling consumer lag exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'rolling consumer lag exception'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_value(self) -> float:
        return round(self.ratio * float(self.grace_days), 2)

    def copy(self) -> RollingConsumerLagException:
        return RollingConsumerLagException(
            code=self.code,
            name=self.name,
            expires_at=self.expires_at,
            tags=self.tags,
            ratio=self.ratio,
            sample_rate=self.sample_rate,
            priority=self.priority,
            margin=self.margin,
            grace_days=self.grace_days,
            owner_id=self.owner_id,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_rolling_consumer_lag_exception(code: str, name: str) -> RollingConsumerLagException:
    """Starts a rolling consumer lag exception in status proposed."""
    return RollingConsumerLagException(
        code=code,
        name=name,
        expires_at=0,
        tags=[],
        ratio=0.0,
        sample_rate=0.0,
        priority=0,
        margin=0.0,
        grace_days=0,
        owner_id="",
        weight=0.0,
        status=RollingConsumerLagExceptionStatus.PROPOSED,
    )


class RollingConsumerLagExceptionRule(Protocol):
    """A rule a rolling consumer lag exception must pass. Check returns its problems, or none."""

    def check(self, item: RollingConsumerLagException) -> list[str]: ...


@dataclass
class RollingConsumerLagExceptionRequiredOwnerIdRule:
    message: str

    def check(self, item: RollingConsumerLagException) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingConsumerLagExceptionCodePrefixRule:
    prefix: str

    def check(self, item: RollingConsumerLagException) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingConsumerLagExceptionCodeLengthRule:
    max_length: int

    def check(self, item: RollingConsumerLagException) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingConsumerLagExceptionRequiredNameRule:
    message: str

    def check(self, item: RollingConsumerLagException) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingConsumerLagExceptionExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: RollingConsumerLagException) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingConsumerLagExceptionPriorityRangeRule:
    min: int
    max: int

    def check(self, item: RollingConsumerLagException) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingConsumerLagExceptionValidator:
    """Runs every rule of a rolling consumer lag exception."""

    rules: list[RollingConsumerLagExceptionRule]

    def validate(self, item: RollingConsumerLagException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingConsumerLagException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingConsumerLagException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_consumer_lag_exception_validator() -> RollingConsumerLagExceptionValidator:
    return RollingConsumerLagExceptionValidator(
        rules=[RollingConsumerLagExceptionRequiredOwnerIdRule(message="rolling consumer lag exception needs an entry"), RollingConsumerLagExceptionCodePrefixRule(prefix="OPS"), RollingConsumerLagExceptionCodeLengthRule(max_length=255), RollingConsumerLagExceptionRequiredNameRule(message="rolling consumer lag exception needs an entry"), RollingConsumerLagExceptionExpiresAtRangeRule(min=32, max=80), RollingConsumerLagExceptionPriorityRangeRule(min=16, max=120)],
    )


class RollingConsumerLagExceptionStore(Protocol):
    """Keeps rolling consumer lag exceptions by code."""

    def find(self, code: str) -> RollingConsumerLagException | None: ...

    def save(self, item: RollingConsumerLagException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingConsumerLagException]: ...


@dataclass
class MemoryRollingConsumerLagExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingConsumerLagException]
    order: list[str]

    def find(self, code: str) -> RollingConsumerLagException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingConsumerLagException) -> None:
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

    def list(self) -> list[RollingConsumerLagException]:
        out: list[RollingConsumerLagException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_consumer_lag_exception_store() -> RollingConsumerLagExceptionStore:
    return MemoryRollingConsumerLagExceptionStore(items={}, order=[])


@dataclass
class CachedRollingConsumerLagExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingConsumerLagExceptionStore
    entries: dict[str, RollingConsumerLagException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingConsumerLagException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingConsumerLagException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingConsumerLagException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingConsumerLagException]:
        return self.inner.list()


def new_cached_rolling_consumer_lag_exception_store(
    inner: MemoryRollingConsumerLagExceptionStore,
    ttl: int,
    clock: Clock,
) -> RollingConsumerLagExceptionStore:
    return CachedRollingConsumerLagExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingConsumerLagExceptionQuery:
    """Selects rolling consumer lag exceptions. Empty fields match all."""

    name: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingConsumerLagException) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingConsumerLagException]) -> list[RollingConsumerLagException]:
        matched: list[RollingConsumerLagException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_consumer_lag_exceptions(
    store: RollingConsumerLagExceptionStore,
    query: RollingConsumerLagExceptionQuery,
) -> list[RollingConsumerLagException]:
    return query.apply(store.list())


@dataclass
class RollingConsumerLagExceptionView:
    """How screens and exports show a rolling consumer lag exception."""

    code: str
    name: str
    expires_at_text: str
    ratio: str
    sample_rate_text: str
    priority: str
    margin: str
    grace_days: str
    owner_id: str
    weight: str
    status_label: str


def to_rolling_consumer_lag_exception_view(item: RollingConsumerLagException) -> RollingConsumerLagExceptionView:
    return RollingConsumerLagExceptionView(
        code=item.code,
        name=item.name,
        expires_at_text=str(item.expires_at),
        ratio=format(item.ratio, ".2f"),
        sample_rate_text=format(item.sample_rate, ".2f"),
        priority=str(item.priority),
        margin=format(item.margin, ".2f"),
        grace_days=str(item.grace_days),
        owner_id=truncate(item.owner_id, 120),
        weight=format(item.weight, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_consumer_lag_exception_views(
    items: list[RollingConsumerLagException],
) -> list[RollingConsumerLagExceptionView]:
    views: list[RollingConsumerLagExceptionView] = []
    for item in items:
        views.append(to_rolling_consumer_lag_exception_view(item))
    return views


def sum_rolling_consumer_lag_exception_view(view: RollingConsumerLagExceptionView) -> float:
    parsed_expires_at = int(view.expires_at_text)
    parsed_ratio = float(view.ratio)
    parsed_sample_rate = float(view.sample_rate_text)
    return float(parsed_expires_at) + parsed_ratio + parsed_sample_rate


@dataclass
class RollingConsumerLagExceptionReport:
    """Totals of rolling consumer lag exceptions by name."""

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


def build_rolling_consumer_lag_exception_report(
    title: str,
    items: list[RollingConsumerLagException],
    clock: Clock,
) -> RollingConsumerLagExceptionReport:
    groups: dict[str, list[RollingConsumerLagException]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollingConsumerLagException] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return RollingConsumerLagExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RollingConsumerLagExceptionManager:
    """Moves rolling consumer lag exceptions through their life cycle and keeps a journal of what it did."""

    store: RollingConsumerLagExceptionStore
    validator: RollingConsumerLagExceptionValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling consumer lag exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingConsumerLagExceptionStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling consumer lag exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingConsumerLagExceptionStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_rolling_consumer_lag_exception_manager(
    store: RollingConsumerLagExceptionStore,
    clock: Clock,
) -> RollingConsumerLagExceptionManager:
    return RollingConsumerLagExceptionManager(
        store=store,
        validator=default_rolling_consumer_lag_exception_validator(),
        clock=clock,
        journal=[],
    )


def classify_rolling_consumer_lag_exception(score: float) -> str:
    """Names the band a rolling consumer lag exception score falls in."""
    if score < 6.4:
        return "ok"
    if score < 91.9:
        return "minimal"
    return "critical"


def rolling_consumer_lag_exception_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400
