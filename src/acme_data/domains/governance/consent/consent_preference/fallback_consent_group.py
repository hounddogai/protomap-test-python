"""Fallback consent groups: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.retention.notice.retention_notice import RetentionNotice
from acme_data.domains.governance.retention.notice.strict_retention_snapshot import strict_retention_snapshot_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class FallbackConsentGroupStatus(StrEnum):
    """Where a fallback consent group is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class FallbackConsentGroup:
    """A fallback consent group. Its code is unique within a tenant."""

    code: str
    title: str
    ends_at: int
    job_id: str
    discount: float
    channel: str
    tags: list[str]
    quantity: int
    row_count: int
    notes: str
    status: FallbackConsentGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackConsentGroupStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackConsentGroupStatus) -> bool:
        match self.status:
            case FallbackConsentGroupStatus.REQUESTED:
                return next_ == FallbackConsentGroupStatus.REVOKED or next_ == FallbackConsentGroupStatus.EXPIRED
            case FallbackConsentGroupStatus.GRANTED:
                match next_:
                    case FallbackConsentGroupStatus.EXPIRED:
                        return True
                return False
            case FallbackConsentGroupStatus.REVOKED:
                return next_ == FallbackConsentGroupStatus.EXPIRED
        return False

    def move_to(self, next_: FallbackConsentGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback consent group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_total(self) -> float:
        return round(self.discount * float(self.ends_at), 2)

    def copy(self) -> FallbackConsentGroup:
        return FallbackConsentGroup(
            code=self.code,
            title=self.title,
            ends_at=self.ends_at,
            job_id=self.job_id,
            discount=self.discount,
            channel=self.channel,
            tags=self.tags,
            quantity=self.quantity,
            row_count=self.row_count,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_fallback_consent_group(code: str, title: str) -> FallbackConsentGroup:
    """Starts a fallback consent group in status requested."""
    return FallbackConsentGroup(
        code=code,
        title=title,
        ends_at=0,
        job_id="",
        discount=0.0,
        channel="",
        tags=[],
        quantity=0,
        row_count=0,
        notes="",
        status=FallbackConsentGroupStatus.REQUESTED,
    )


class FallbackConsentGroupRule(Protocol):
    """A rule a fallback consent group must pass. Check returns its problems, or none."""

    def check(self, item: FallbackConsentGroup) -> list[str]: ...


@dataclass
class FallbackConsentGroupChannelLengthRule:
    max_length: int

    def check(self, item: FallbackConsentGroup) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackConsentGroupJobIdLengthRule:
    max_length: int

    def check(self, item: FallbackConsentGroup) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackConsentGroupRequiredChannelRule:
    message: str

    def check(self, item: FallbackConsentGroup) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackConsentGroupQuantityRangeRule:
    min: int
    max: int

    def check(self, item: FallbackConsentGroup) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackConsentGroupValidator:
    """Runs every rule of a fallback consent group."""

    rules: list[FallbackConsentGroupRule]

    def validate(self, item: FallbackConsentGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackConsentGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackConsentGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_consent_group_validator() -> FallbackConsentGroupValidator:
    return FallbackConsentGroupValidator(
        rules=[FallbackConsentGroupChannelLengthRule(max_length=80), FallbackConsentGroupJobIdLengthRule(max_length=16), FallbackConsentGroupRequiredChannelRule(message="fallback consent group needs this field"), FallbackConsentGroupQuantityRangeRule(min=16, max=86400)],
    )


class FallbackConsentGroupStore(Protocol):
    """Keeps fallback consent groups by code."""

    def find(self, code: str) -> FallbackConsentGroup | None: ...

    def save(self, item: FallbackConsentGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackConsentGroup]: ...


@dataclass
class MemoryFallbackConsentGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackConsentGroup]
    order: list[str]

    def find(self, code: str) -> FallbackConsentGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackConsentGroup) -> None:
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

    def list(self) -> list[FallbackConsentGroup]:
        out: list[FallbackConsentGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_consent_group_store() -> FallbackConsentGroupStore:
    return MemoryFallbackConsentGroupStore(items={}, order=[])


@dataclass
class CachedFallbackConsentGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackConsentGroupStore
    entries: dict[str, FallbackConsentGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackConsentGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackConsentGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackConsentGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackConsentGroup]:
        return self.inner.list()


def new_cached_fallback_consent_group_store(
    inner: MemoryFallbackConsentGroupStore,
    ttl: int,
    clock: Clock,
) -> FallbackConsentGroupStore:
    return CachedFallbackConsentGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackConsentGroupQuery:
    """Selects fallback consent groups. Empty fields match all."""

    channel: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackConsentGroup) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackConsentGroup]) -> list[FallbackConsentGroup]:
        matched: list[FallbackConsentGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_consent_groups(
    store: FallbackConsentGroupStore,
    query: FallbackConsentGroupQuery,
) -> list[FallbackConsentGroup]:
    return query.apply(store.list())


class FallbackConsentGroupModifier(Protocol):
    """One step of the fallback consent group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackConsentGroup, value: float) -> float: ...


@dataclass
class MinimumFallbackConsentGroupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackConsentGroup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ChannelFallbackConsentGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: FallbackConsentGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentFallbackConsentGroupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackConsentGroup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredFallbackConsentGroupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackConsentGroup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedFallbackConsentGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackConsentGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FallbackConsentGroupEngine:
    """Runs the fallback consent group steps in order and keeps a trace of each."""

    steps: list[FallbackConsentGroupModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: FallbackConsentGroup) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackConsentGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_fallback_consent_group_engine(flags: Registry) -> FallbackConsentGroupEngine:
    return FallbackConsentGroupEngine(
        steps=[MinimumFallbackConsentGroupAdjuster(minimum=46.0), ChannelFallbackConsentGroupAdjuster(factors={"online": 0.9}), PercentFallbackConsentGroupAdjuster(percent=-9.7), TieredFallbackConsentGroupAdjuster(bounds=[1199.0, 1256.0, 6005.0, 6089.0], rates=[0.8, 0.88, 1.09, 0.94]), FlaggedFallbackConsentGroupAdjuster(flags=flags, flag="fallback-consent-group-capped", percent=-2.1)],
        trace=[],
        floor=0.2,
        ceiling=98417.2,
    )


@dataclass
class FallbackConsentGroupView:
    """How screens and exports show a fallback consent group."""

    code: str
    title: str
    ends_at: str
    job_id: str
    discount_text: str
    channel: str
    quantity_text: str
    row_count: str
    notes_text: str
    status_label: str


def to_fallback_consent_group_view(item: FallbackConsentGroup) -> FallbackConsentGroupView:
    return FallbackConsentGroupView(
        code=item.code,
        title=item.title,
        ends_at=str(item.ends_at),
        job_id=truncate(item.job_id, 64),
        discount_text=format(item.discount, ".2f"),
        channel=item.channel,
        quantity_text=str(item.quantity),
        row_count=str(item.row_count),
        notes_text=truncate(item.notes, 120),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_consent_group_views(items: list[FallbackConsentGroup]) -> list[FallbackConsentGroupView]:
    views: list[FallbackConsentGroupView] = []
    for item in items:
        views.append(to_fallback_consent_group_view(item))
    return views


def sum_fallback_consent_group_view(view: FallbackConsentGroupView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_discount = float(view.discount_text)
    parsed_quantity = int(view.quantity_text)
    return float(parsed_ends_at) + parsed_discount + float(parsed_quantity)


@dataclass
class FallbackConsentGroupReport:
    """Totals of fallback consent groups by channel."""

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


def build_fallback_consent_group_report(
    title: str,
    items: list[FallbackConsentGroup],
    clock: Clock,
) -> FallbackConsentGroupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return FallbackConsentGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackConsentGroupDesk:
    """Moves fallback consent groups through their life cycle and keeps a journal of what it did."""

    store: FallbackConsentGroupStore
    validator: FallbackConsentGroupValidator
    clock: Clock
    journal: list[str]
    engine: FallbackConsentGroupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback consent group {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackConsentGroupStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback consent group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackConsentGroupStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback consent group {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_fallback_consent_group_desk(
    store: FallbackConsentGroupStore,
    clock: Clock,
    flags: Registry,
) -> FallbackConsentGroupDesk:
    return FallbackConsentGroupDesk(
        store=store,
        validator=default_fallback_consent_group_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_consent_group_engine(flags),
    )


def fallback_consent_group_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def fallback_consent_group_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_retention_notices_for_group(items: list[RetentionNotice]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_fallback_consent_groups_from_notice(items: list[RetentionNotice]) -> list[FallbackConsentGroup]:
    out: list[FallbackConsentGroup] = []
    for item in items:
        derived = new_fallback_consent_group(item.code + "-plan", item.label())
        out.append(derived)
    return out


def apply_fallback_consent_group(item: FallbackConsentGroup) -> float:
    return strict_retention_snapshot_weight(1, True)
