"""Legacy certification digests: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyCertificationDigestStatus(StrEnum):
    """Where a legacy certification digest is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LegacyCertificationDigest:
    """A legacy certification digest as the certification team keeps it."""

    code: str
    name: str
    margin: float
    source: str
    maximum: float
    starts_at: int
    label: str
    status: LegacyCertificationDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyCertificationDigestStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LegacyCertificationDigestStatus) -> bool:
        match self.status:
            case LegacyCertificationDigestStatus.PROPOSED:
                return next_ == LegacyCertificationDigestStatus.WITHDRAWN
            case LegacyCertificationDigestStatus.APPROVED:
                return next_ == LegacyCertificationDigestStatus.REJECTED or next_ == LegacyCertificationDigestStatus.WITHDRAWN
            case LegacyCertificationDigestStatus.REJECTED:
                return next_ == LegacyCertificationDigestStatus.WITHDRAWN
        return False

    def move_to(self, next_: LegacyCertificationDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy certification digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_value(self) -> float:
        return round(float(self.starts_at) - self.maximum, 2)

    def copy(self) -> LegacyCertificationDigest:
        return LegacyCertificationDigest(
            code=self.code,
            name=self.name,
            margin=self.margin,
            source=self.source,
            maximum=self.maximum,
            starts_at=self.starts_at,
            label=self.label,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_legacy_certification_digest(code: str, name: str) -> LegacyCertificationDigest:
    """Starts a legacy certification digest in status proposed."""
    return LegacyCertificationDigest(
        code=code,
        name=name,
        margin=0.0,
        source="",
        maximum=0.0,
        starts_at=0,
        label="",
        status=LegacyCertificationDigestStatus.PROPOSED,
    )


class LegacyCertificationDigestRule(Protocol):
    """A rule a legacy certification digest must pass. Check returns its problems, or none."""

    def check(self, item: LegacyCertificationDigest) -> list[str]: ...


@dataclass
class LegacyCertificationDigestCodePrefixRule:
    prefix: str

    def check(self, item: LegacyCertificationDigest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyCertificationDigestRequiredCodeRule:
    message: str

    def check(self, item: LegacyCertificationDigest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyCertificationDigestStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: LegacyCertificationDigest) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyCertificationDigestMaximumRangeRule:
    min: float
    max: float

    def check(self, item: LegacyCertificationDigest) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class LegacyCertificationDigestSourceLengthRule:
    max_length: int

    def check(self, item: LegacyCertificationDigest) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyCertificationDigestLabelLengthRule:
    max_length: int

    def check(self, item: LegacyCertificationDigest) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyCertificationDigestValidator:
    """Runs every rule of a legacy certification digest."""

    rules: list[LegacyCertificationDigestRule]

    def validate(self, item: LegacyCertificationDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyCertificationDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyCertificationDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_certification_digest_validator() -> LegacyCertificationDigestValidator:
    return LegacyCertificationDigestValidator(
        rules=[LegacyCertificationDigestCodePrefixRule(prefix="OPS"), LegacyCertificationDigestRequiredCodeRule(message="legacy certification digest needs a value"), LegacyCertificationDigestStartsAtRangeRule(min=64, max=120), LegacyCertificationDigestMaximumRangeRule(min=1.0, max=2592.6), LegacyCertificationDigestSourceLengthRule(max_length=32), LegacyCertificationDigestLabelLengthRule(max_length=3600)],
    )


class LegacyCertificationDigestStore(Protocol):
    """Keeps legacy certification digests by code."""

    def find(self, code: str) -> LegacyCertificationDigest | None: ...

    def save(self, item: LegacyCertificationDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyCertificationDigest]: ...


@dataclass
class MemoryLegacyCertificationDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyCertificationDigest]
    order: list[str]

    def find(self, code: str) -> LegacyCertificationDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyCertificationDigest) -> None:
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

    def list(self) -> list[LegacyCertificationDigest]:
        out: list[LegacyCertificationDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_certification_digest_store() -> LegacyCertificationDigestStore:
    return MemoryLegacyCertificationDigestStore(items={}, order=[])


@dataclass
class CachedLegacyCertificationDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyCertificationDigestStore
    entries: dict[str, LegacyCertificationDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyCertificationDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyCertificationDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyCertificationDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyCertificationDigest]:
        return self.inner.list()


def new_cached_legacy_certification_digest_store(
    inner: MemoryLegacyCertificationDigestStore,
    ttl: int,
    clock: Clock,
) -> LegacyCertificationDigestStore:
    return CachedLegacyCertificationDigestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyCertificationDigestQuery:
    """Selects legacy certification digests. Empty fields match all."""

    source: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyCertificationDigest) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyCertificationDigest]) -> list[LegacyCertificationDigest]:
        matched: list[LegacyCertificationDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_certification_digests(
    store: LegacyCertificationDigestStore,
    query: LegacyCertificationDigestQuery,
) -> list[LegacyCertificationDigest]:
    return query.apply(store.list())


@dataclass
class LegacyCertificationDigestReport:
    """Totals of legacy certification digests by source."""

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


def build_legacy_certification_digest_report(
    title: str,
    items: list[LegacyCertificationDigest],
    clock: Clock,
) -> LegacyCertificationDigestReport:
    groups: dict[str, list[LegacyCertificationDigest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyCertificationDigest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return LegacyCertificationDigestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LegacyCertificationDigestService:
    """Moves legacy certification digests through their life cycle and keeps a journal of what it did."""

    store: LegacyCertificationDigestStore
    validator: LegacyCertificationDigestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy certification digest {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyCertificationDigestStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy certification digest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyCertificationDigestStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_legacy_certification_digest_service(
    store: LegacyCertificationDigestStore,
    clock: Clock,
) -> LegacyCertificationDigestService:
    return LegacyCertificationDigestService(
        store=store,
        validator=default_legacy_certification_digest_validator(),
        clock=clock,
        journal=[],
    )


def probe_legacy_certification_digest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-certification-digest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_legacy_certification_digest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
