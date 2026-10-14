"""Default consumer lag digests: the record, its validation rules, stores, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultConsumerLagDigestStatus(StrEnum):
    """Where a default consumer lag digest is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class DefaultConsumerLagDigest:
    """A default consumer lag digest. Its code is unique within a tenant."""

    code: str
    label: str
    column: str
    limit: int
    drift: float
    segment: str
    job_id: str
    status: DefaultConsumerLagDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultConsumerLagDigestStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: DefaultConsumerLagDigestStatus) -> bool:
        match self.status:
            case DefaultConsumerLagDigestStatus.NEW:
                match next_:
                    case DefaultConsumerLagDigestStatus.QUEUED | DefaultConsumerLagDigestStatus.RUNNING:
                        return True
                return False
            case DefaultConsumerLagDigestStatus.QUEUED:
                return next_ == DefaultConsumerLagDigestStatus.FAILED
            case DefaultConsumerLagDigestStatus.RUNNING:
                match next_:
                    case DefaultConsumerLagDigestStatus.FAILED:
                        return True
                return False
            case DefaultConsumerLagDigestStatus.DONE:
                return next_ == DefaultConsumerLagDigestStatus.FAILED
        return False

    def move_to(self, next_: DefaultConsumerLagDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default consumer lag digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'default consumer lag digest'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(float(self.limit) + self.drift, 2)

    def copy(self) -> DefaultConsumerLagDigest:
        return DefaultConsumerLagDigest(
            code=self.code,
            label=self.label,
            column=self.column,
            limit=self.limit,
            drift=self.drift,
            segment=self.segment,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_default_consumer_lag_digest(code: str, label: str) -> DefaultConsumerLagDigest:
    """Starts a default consumer lag digest in status new."""
    return DefaultConsumerLagDigest(
        code=code,
        label=label,
        column="",
        limit=0,
        drift=0.0,
        segment="",
        job_id="",
        status=DefaultConsumerLagDigestStatus.NEW,
    )


class DefaultConsumerLagDigestRule(Protocol):
    """A rule a default consumer lag digest must pass. Check returns its problems, or none."""

    def check(self, item: DefaultConsumerLagDigest) -> list[str]: ...


@dataclass
class DefaultConsumerLagDigestRequiredSegmentRule:
    message: str

    def check(self, item: DefaultConsumerLagDigest) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultConsumerLagDigestRequiredColumnRule:
    message: str

    def check(self, item: DefaultConsumerLagDigest) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultConsumerLagDigestLimitRangeRule:
    min: int
    max: int

    def check(self, item: DefaultConsumerLagDigest) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class DefaultConsumerLagDigestCodeLengthRule:
    max_length: int

    def check(self, item: DefaultConsumerLagDigest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultConsumerLagDigestValidator:
    """Runs every rule of a default consumer lag digest."""

    rules: list[DefaultConsumerLagDigestRule]

    def validate(self, item: DefaultConsumerLagDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultConsumerLagDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultConsumerLagDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_consumer_lag_digest_validator() -> DefaultConsumerLagDigestValidator:
    return DefaultConsumerLagDigestValidator(
        rules=[DefaultConsumerLagDigestRequiredSegmentRule(message="default consumer lag digest needs an entry"), DefaultConsumerLagDigestRequiredColumnRule(message="default consumer lag digest needs an entry"), DefaultConsumerLagDigestLimitRangeRule(min=32, max=3600), DefaultConsumerLagDigestCodeLengthRule(max_length=32)],
    )


class DefaultConsumerLagDigestStore(Protocol):
    """Keeps default consumer lag digests by code."""

    def find(self, code: str) -> DefaultConsumerLagDigest | None: ...

    def save(self, item: DefaultConsumerLagDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultConsumerLagDigest]: ...


@dataclass
class MemoryDefaultConsumerLagDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultConsumerLagDigest]
    order: list[str]

    def find(self, code: str) -> DefaultConsumerLagDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultConsumerLagDigest) -> None:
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

    def list(self) -> list[DefaultConsumerLagDigest]:
        out: list[DefaultConsumerLagDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_consumer_lag_digest_store() -> DefaultConsumerLagDigestStore:
    return MemoryDefaultConsumerLagDigestStore(items={}, order=[])


@dataclass
class CachedDefaultConsumerLagDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultConsumerLagDigestStore
    entries: dict[str, DefaultConsumerLagDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultConsumerLagDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultConsumerLagDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultConsumerLagDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultConsumerLagDigest]:
        return self.inner.list()


def new_cached_default_consumer_lag_digest_store(
    inner: MemoryDefaultConsumerLagDigestStore,
    ttl: int,
    clock: Clock,
) -> DefaultConsumerLagDigestStore:
    return CachedDefaultConsumerLagDigestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultConsumerLagDigestQuery:
    """Selects default consumer lag digests. Empty fields match all."""

    segment: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultConsumerLagDigest) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultConsumerLagDigest]) -> list[DefaultConsumerLagDigest]:
        matched: list[DefaultConsumerLagDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_consumer_lag_digests(
    store: DefaultConsumerLagDigestStore,
    query: DefaultConsumerLagDigestQuery,
) -> list[DefaultConsumerLagDigest]:
    return query.apply(store.list())


@dataclass
class DefaultConsumerLagDigestView:
    """How screens and exports show a default consumer lag digest."""

    code_text: str
    label_text: str
    column: str
    limit: str
    drift: str
    segment: str
    job_id_text: str
    status_label: str


def to_default_consumer_lag_digest_view(item: DefaultConsumerLagDigest) -> DefaultConsumerLagDigestView:
    return DefaultConsumerLagDigestView(
        code_text=truncate(item.code, 40),
        label_text=truncate(item.label, 40),
        column=item.column,
        limit=str(item.limit),
        drift=format(item.drift, ".2f"),
        segment=item.segment,
        job_id_text=truncate(item.job_id, 80),
        status_label=f"{item.status}".upper(),
    )


def to_default_consumer_lag_digest_views(
    items: list[DefaultConsumerLagDigest],
) -> list[DefaultConsumerLagDigestView]:
    views: list[DefaultConsumerLagDigestView] = []
    for item in items:
        views.append(to_default_consumer_lag_digest_view(item))
    return views


def sum_default_consumer_lag_digest_view(view: DefaultConsumerLagDigestView) -> float:
    parsed_limit = int(view.limit)
    parsed_drift = float(view.drift)
    return float(parsed_limit) + parsed_drift


@dataclass
class DefaultConsumerLagDigestReport:
    """Totals of default consumer lag digests by segment."""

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


def build_default_consumer_lag_digest_report(
    title: str,
    items: list[DefaultConsumerLagDigest],
    clock: Clock,
) -> DefaultConsumerLagDigestReport:
    groups: dict[str, list[DefaultConsumerLagDigest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DefaultConsumerLagDigest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_volume()), 2)
        counts[key] = len(members)
    return DefaultConsumerLagDigestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DefaultConsumerLagDigestWorkflow:
    """Moves default consumer lag digests through their life cycle and keeps a journal of what it did."""

    store: DefaultConsumerLagDigestStore
    validator: DefaultConsumerLagDigestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default consumer lag digest {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultConsumerLagDigestStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default consumer lag digest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultConsumerLagDigestStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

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


def new_default_consumer_lag_digest_workflow(
    store: DefaultConsumerLagDigestStore,
    clock: Clock,
) -> DefaultConsumerLagDigestWorkflow:
    return DefaultConsumerLagDigestWorkflow(
        store=store,
        validator=default_default_consumer_lag_digest_validator(),
        clock=clock,
        journal=[],
    )


def probe_default_consumer_lag_digest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-consumer-lag-digest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_default_consumer_lag_digest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
