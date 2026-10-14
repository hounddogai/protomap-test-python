"""Lenient measure digests: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientMeasureDigestStatus(StrEnum):
    """Where a lenient measure digest is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LenientMeasureDigest:
    """One lenient measure digest, with what the planners need to act on it."""

    code: str
    name: str
    quantity: int
    currency: str
    category: str
    feature_name: str
    segment: str
    source: str
    notes: str
    status: LenientMeasureDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientMeasureDigestStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LenientMeasureDigestStatus) -> bool:
        match self.status:
            case LenientMeasureDigestStatus.NEW:
                return next_ == LenientMeasureDigestStatus.QUEUED or next_ == LenientMeasureDigestStatus.FAILED
            case LenientMeasureDigestStatus.QUEUED:
                return next_ == LenientMeasureDigestStatus.RUNNING
            case LenientMeasureDigestStatus.RUNNING:
                match next_:
                    case LenientMeasureDigestStatus.FAILED:
                        return True
                return False
            case LenientMeasureDigestStatus.DONE:
                match next_:
                    case LenientMeasureDigestStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientMeasureDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient measure digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'lenient measure digest'} {self.code}"

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> LenientMeasureDigest:
        return LenientMeasureDigest(
            code=self.code,
            name=self.name,
            quantity=self.quantity,
            currency=self.currency,
            category=self.category,
            feature_name=self.feature_name,
            segment=self.segment,
            source=self.source,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_lenient_measure_digest(code: str, name: str) -> LenientMeasureDigest:
    """Starts a lenient measure digest in status new."""
    return LenientMeasureDigest(
        code=code,
        name=name,
        quantity=0,
        currency="",
        category="",
        feature_name="",
        segment="",
        source="",
        notes="",
        status=LenientMeasureDigestStatus.NEW,
    )


class LenientMeasureDigestRule(Protocol):
    """A rule a lenient measure digest must pass. Check returns its problems, or none."""

    def check(self, item: LenientMeasureDigest) -> list[str]: ...


@dataclass
class LenientMeasureDigestCodePrefixRule:
    prefix: str

    def check(self, item: LenientMeasureDigest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientMeasureDigestCodeLengthRule:
    max_length: int

    def check(self, item: LenientMeasureDigest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientMeasureDigestNameLengthRule:
    max_length: int

    def check(self, item: LenientMeasureDigest) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientMeasureDigestRequiredCurrencyRule:
    message: str

    def check(self, item: LenientMeasureDigest) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientMeasureDigestRequiredCodeRule:
    message: str

    def check(self, item: LenientMeasureDigest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientMeasureDigestRequiredNameRule:
    message: str

    def check(self, item: LenientMeasureDigest) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientMeasureDigestValidator:
    """Runs every rule of a lenient measure digest."""

    rules: list[LenientMeasureDigestRule]

    def validate(self, item: LenientMeasureDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientMeasureDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientMeasureDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_measure_digest_validator() -> LenientMeasureDigestValidator:
    return LenientMeasureDigestValidator(
        rules=[LenientMeasureDigestCodePrefixRule(prefix="Q"), LenientMeasureDigestCodeLengthRule(max_length=120), LenientMeasureDigestNameLengthRule(max_length=80), LenientMeasureDigestRequiredCurrencyRule(message="lenient measure digest needs this field"), LenientMeasureDigestRequiredCodeRule(message="lenient measure digest needs a value"), LenientMeasureDigestRequiredNameRule(message="lenient measure digest needs an entry")],
    )


class LenientMeasureDigestStore(Protocol):
    """Keeps lenient measure digests by code."""

    def find(self, code: str) -> LenientMeasureDigest | None: ...

    def save(self, item: LenientMeasureDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientMeasureDigest]: ...


@dataclass
class MemoryLenientMeasureDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientMeasureDigest]
    order: list[str]

    def find(self, code: str) -> LenientMeasureDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientMeasureDigest) -> None:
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

    def list(self) -> list[LenientMeasureDigest]:
        out: list[LenientMeasureDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_measure_digest_store() -> LenientMeasureDigestStore:
    return MemoryLenientMeasureDigestStore(items={}, order=[])


@dataclass
class CachedLenientMeasureDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientMeasureDigestStore
    entries: dict[str, LenientMeasureDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientMeasureDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientMeasureDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientMeasureDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientMeasureDigest]:
        return self.inner.list()


def new_cached_lenient_measure_digest_store(
    inner: MemoryLenientMeasureDigestStore,
    ttl: int,
    clock: Clock,
) -> LenientMeasureDigestStore:
    return CachedLenientMeasureDigestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientMeasureDigestQuery:
    """Selects lenient measure digests. Empty fields match all."""

    category: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientMeasureDigest) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientMeasureDigest]) -> list[LenientMeasureDigest]:
        matched: list[LenientMeasureDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_measure_digests(
    store: LenientMeasureDigestStore,
    query: LenientMeasureDigestQuery,
) -> list[LenientMeasureDigest]:
    return query.apply(store.list())


@dataclass
class LenientMeasureDigestReport:
    """Totals of lenient measure digests by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_lenient_measure_digest_report(
    title: str,
    items: list[LenientMeasureDigest],
    clock: Clock,
) -> LenientMeasureDigestReport:
    groups: dict[str, list[LenientMeasureDigest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientMeasureDigest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return LenientMeasureDigestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientMeasureDigestCoordinator:
    """Moves lenient measure digests through their life cycle and keeps a journal of what it did."""

    store: LenientMeasureDigestStore
    validator: LenientMeasureDigestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient measure digest {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientMeasureDigestStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient measure digest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientMeasureDigestStatus.FAILED)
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


def new_lenient_measure_digest_coordinator(
    store: LenientMeasureDigestStore,
    clock: Clock,
) -> LenientMeasureDigestCoordinator:
    return LenientMeasureDigestCoordinator(
        store=store,
        validator=default_lenient_measure_digest_validator(),
        clock=clock,
        journal=[],
    )


def probe_lenient_measure_digest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-measure-digest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_lenient_measure_digest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
