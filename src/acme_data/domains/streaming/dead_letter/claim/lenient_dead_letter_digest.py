"""Lenient dead letter digests: the record, its validation rules, stores, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.schema.schema_agreement.seasonal_schema_metric import (
    SeasonalSchemaMetric,
    seasonal_schema_metric_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientDeadLetterDigestStatus(StrEnum):
    """Where a lenient dead letter digest is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LenientDeadLetterDigest:
    """A lenient dead letter digest. Its code is unique within a tenant."""

    code: str
    name: str
    ceiling: float
    visible: bool
    contact_email: str
    watermark: int
    active: bool
    channel: str
    discount: float
    country: str
    status: LenientDeadLetterDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientDeadLetterDigestStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LenientDeadLetterDigestStatus) -> bool:
        match self.status:
            case LenientDeadLetterDigestStatus.OPEN:
                match next_:
                    case LenientDeadLetterDigestStatus.REOPENED:
                        return True
                return False
            case LenientDeadLetterDigestStatus.IN_REVIEW:
                return next_ == LenientDeadLetterDigestStatus.RESOLVED
            case LenientDeadLetterDigestStatus.RESOLVED:
                return next_ == LenientDeadLetterDigestStatus.REOPENED or next_ == LenientDeadLetterDigestStatus.ARCHIVED
            case LenientDeadLetterDigestStatus.REOPENED:
                match next_:
                    case LenientDeadLetterDigestStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientDeadLetterDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient dead letter digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def projected_load(self) -> float:
        return round(self.ceiling + float(self.watermark), 2)

    def copy(self) -> LenientDeadLetterDigest:
        return LenientDeadLetterDigest(
            code=self.code,
            name=self.name,
            ceiling=self.ceiling,
            visible=self.visible,
            contact_email=self.contact_email,
            watermark=self.watermark,
            active=self.active,
            channel=self.channel,
            discount=self.discount,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_lenient_dead_letter_digest(code: str, name: str) -> LenientDeadLetterDigest:
    """Starts a lenient dead letter digest in status open."""
    return LenientDeadLetterDigest(
        code=code,
        name=name,
        ceiling=0.0,
        visible=False,
        contact_email="",
        watermark=0,
        active=False,
        channel="",
        discount=0.0,
        country="",
        status=LenientDeadLetterDigestStatus.OPEN,
    )


class LenientDeadLetterDigestRule(Protocol):
    """A rule a lenient dead letter digest must pass. Check returns its problems, or none."""

    def check(self, item: LenientDeadLetterDigest) -> list[str]: ...


@dataclass
class LenientDeadLetterDigestCodePrefixRule:
    prefix: str

    def check(self, item: LenientDeadLetterDigest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientDeadLetterDigestChannelLengthRule:
    max_length: int

    def check(self, item: LenientDeadLetterDigest) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientDeadLetterDigestRequiredChannelRule:
    message: str

    def check(self, item: LenientDeadLetterDigest) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientDeadLetterDigestValidator:
    """Runs every rule of a lenient dead letter digest."""

    rules: list[LenientDeadLetterDigestRule]

    def validate(self, item: LenientDeadLetterDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientDeadLetterDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientDeadLetterDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_dead_letter_digest_validator() -> LenientDeadLetterDigestValidator:
    return LenientDeadLetterDigestValidator(
        rules=[LenientDeadLetterDigestCodePrefixRule(prefix="OPS"), LenientDeadLetterDigestChannelLengthRule(max_length=64), LenientDeadLetterDigestRequiredChannelRule(message="lenient dead letter digest needs a value")],
    )


class LenientDeadLetterDigestStore(Protocol):
    """Keeps lenient dead letter digests by code."""

    def find(self, code: str) -> LenientDeadLetterDigest | None: ...

    def save(self, item: LenientDeadLetterDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientDeadLetterDigest]: ...


@dataclass
class MemoryLenientDeadLetterDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientDeadLetterDigest]
    order: list[str]

    def find(self, code: str) -> LenientDeadLetterDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientDeadLetterDigest) -> None:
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

    def list(self) -> list[LenientDeadLetterDigest]:
        out: list[LenientDeadLetterDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_dead_letter_digest_store() -> LenientDeadLetterDigestStore:
    return MemoryLenientDeadLetterDigestStore(items={}, order=[])


@dataclass
class CachedLenientDeadLetterDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientDeadLetterDigestStore
    entries: dict[str, LenientDeadLetterDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientDeadLetterDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientDeadLetterDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientDeadLetterDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientDeadLetterDigest]:
        return self.inner.list()


def new_cached_lenient_dead_letter_digest_store(
    inner: MemoryLenientDeadLetterDigestStore,
    ttl: int,
    clock: Clock,
) -> LenientDeadLetterDigestStore:
    return CachedLenientDeadLetterDigestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientDeadLetterDigestQuery:
    """Selects lenient dead letter digests. Empty fields match all."""

    channel: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientDeadLetterDigest) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientDeadLetterDigest]) -> list[LenientDeadLetterDigest]:
        matched: list[LenientDeadLetterDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_dead_letter_digests(
    store: LenientDeadLetterDigestStore,
    query: LenientDeadLetterDigestQuery,
) -> list[LenientDeadLetterDigest]:
    return query.apply(store.list())


@dataclass
class LenientDeadLetterDigestReport:
    """Totals of lenient dead letter digests by channel."""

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


def build_lenient_dead_letter_digest_report(
    title: str,
    items: list[LenientDeadLetterDigest],
    clock: Clock,
) -> LenientDeadLetterDigestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return LenientDeadLetterDigestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientDeadLetterDigestDesk:
    """Moves lenient dead letter digests through their life cycle and keeps a journal of what it did."""

    store: LenientDeadLetterDigestStore
    validator: LenientDeadLetterDigestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient dead letter digest {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientDeadLetterDigestStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient dead letter digest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientDeadLetterDigestStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_lenient_dead_letter_digest_desk(
    store: LenientDeadLetterDigestStore,
    clock: Clock,
) -> LenientDeadLetterDigestDesk:
    return LenientDeadLetterDigestDesk(
        store=store,
        validator=default_lenient_dead_letter_digest_validator(),
        clock=clock,
        journal=[],
    )


def lenient_dead_letter_digest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 24262.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 24262.0:
            break
        spent += amount
        accepted += 1
    return accepted


def lenient_dead_letter_digest_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def lenient_dead_letter_digest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def lenient_dead_letter_digest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.64
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_seasonal_schema_metrics_for_digest(items: list[SeasonalSchemaMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_lenient_dead_letter_digests_from_metric(
    items: list[SeasonalSchemaMetric],
) -> list[LenientDeadLetterDigest]:
    out: list[LenientDeadLetterDigest] = []
    for item in items:
        derived = new_lenient_dead_letter_digest(item.code + "-plan", item.label())
        out.append(derived)
    return out


def reconcile_lenient_dead_letter_digest(item: LenientDeadLetterDigest) -> float:
    return seasonal_schema_metric_weight(5, True)
