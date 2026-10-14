"""Dead letter agreements: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DeadLetterAgreementStatus(StrEnum):
    """Where a dead letter agreement is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class DeadLetterAgreement:
    """One dead letter agreement, with what the planners need to act on it."""

    code: str
    name: str
    currency: str
    ceiling: float
    watermark: int
    threshold: float
    source: str
    channel: str
    cost: float
    expires_at: int
    column: str
    status: DeadLetterAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeadLetterAgreementStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: DeadLetterAgreementStatus) -> bool:
        match self.status:
            case DeadLetterAgreementStatus.DRAFT:
                match next_:
                    case DeadLetterAgreementStatus.SUSPENDED:
                        return True
                return False
            case DeadLetterAgreementStatus.PENDING:
                match next_:
                    case DeadLetterAgreementStatus.ACTIVE:
                        return True
                return False
            case DeadLetterAgreementStatus.ACTIVE:
                return next_ == DeadLetterAgreementStatus.CLOSED
            case DeadLetterAgreementStatus.SUSPENDED:
                return next_ == DeadLetterAgreementStatus.CLOSED
        return False

    def move_to(self, next_: DeadLetterAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dead letter agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def adjusted_volume(self) -> float:
        return round(self.threshold + float(self.watermark), 2)

    def copy(self) -> DeadLetterAgreement:
        return DeadLetterAgreement(
            code=self.code,
            name=self.name,
            currency=self.currency,
            ceiling=self.ceiling,
            watermark=self.watermark,
            threshold=self.threshold,
            source=self.source,
            channel=self.channel,
            cost=self.cost,
            expires_at=self.expires_at,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_dead_letter_agreement(code: str, name: str) -> DeadLetterAgreement:
    """Starts a dead letter agreement in status draft."""
    return DeadLetterAgreement(
        code=code,
        name=name,
        currency="",
        ceiling=0.0,
        watermark=0,
        threshold=0.0,
        source="",
        channel="",
        cost=0.0,
        expires_at=0,
        column="",
        status=DeadLetterAgreementStatus.DRAFT,
    )


class DeadLetterAgreementRule(Protocol):
    """A rule a dead letter agreement must pass. Check returns its problems, or none."""

    def check(self, item: DeadLetterAgreement) -> list[str]: ...


@dataclass
class DeadLetterAgreementCostRangeRule:
    min: float
    max: float

    def check(self, item: DeadLetterAgreement) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class DeadLetterAgreementRequiredNameRule:
    message: str

    def check(self, item: DeadLetterAgreement) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class DeadLetterAgreementCeilingRangeRule:
    min: float
    max: float

    def check(self, item: DeadLetterAgreement) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DeadLetterAgreementAllowedChannelRule:
    allowed: list[str]

    def check(self, item: DeadLetterAgreement) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.channel) in self.allowed:
            return [f"channel {item.channel} is inconsistent"]
        return []


@dataclass
class DeadLetterAgreementCurrencyLengthRule:
    max_length: int

    def check(self, item: DeadLetterAgreement) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeadLetterAgreementCodeLengthRule:
    max_length: int

    def check(self, item: DeadLetterAgreement) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeadLetterAgreementValidator:
    """Runs every rule of a dead letter agreement."""

    rules: list[DeadLetterAgreementRule]

    def validate(self, item: DeadLetterAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DeadLetterAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeadLetterAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dead_letter_agreement_validator() -> DeadLetterAgreementValidator:
    return DeadLetterAgreementValidator(
        rules=[DeadLetterAgreementCostRangeRule(min=6.5, max=2436.5), DeadLetterAgreementRequiredNameRule(message="dead letter agreement needs this field"), DeadLetterAgreementCeilingRangeRule(min=8.1, max=288.9), DeadLetterAgreementAllowedChannelRule(allowed=["rolling"]), DeadLetterAgreementCurrencyLengthRule(max_length=32), DeadLetterAgreementCodeLengthRule(max_length=120)],
    )


class DeadLetterAgreementStore(Protocol):
    """Keeps dead letter agreements by code."""

    def find(self, code: str) -> DeadLetterAgreement | None: ...

    def save(self, item: DeadLetterAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeadLetterAgreement]: ...


@dataclass
class MemoryDeadLetterAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeadLetterAgreement]
    order: list[str]

    def find(self, code: str) -> DeadLetterAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeadLetterAgreement) -> None:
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

    def list(self) -> list[DeadLetterAgreement]:
        out: list[DeadLetterAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dead_letter_agreement_store() -> DeadLetterAgreementStore:
    return MemoryDeadLetterAgreementStore(items={}, order=[])


@dataclass
class CachedDeadLetterAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeadLetterAgreementStore
    entries: dict[str, DeadLetterAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeadLetterAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeadLetterAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeadLetterAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeadLetterAgreement]:
        return self.inner.list()


def new_cached_dead_letter_agreement_store(
    inner: MemoryDeadLetterAgreementStore,
    ttl: int,
    clock: Clock,
) -> DeadLetterAgreementStore:
    return CachedDeadLetterAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DeadLetterAgreementQuery:
    """Selects dead letter agreements. Empty fields match all."""

    source: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: DeadLetterAgreement) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeadLetterAgreement]) -> list[DeadLetterAgreement]:
        matched: list[DeadLetterAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dead_letter_agreements(
    store: DeadLetterAgreementStore,
    query: DeadLetterAgreementQuery,
) -> list[DeadLetterAgreement]:
    return query.apply(store.list())


@dataclass
class DeadLetterAgreementView:
    """How screens and exports show a dead letter agreement."""

    code: str
    name_text: str
    currency_text: str
    ceiling: str
    watermark: str
    threshold_text: str
    source: str
    channel_text: str
    cost: str
    expires_at: str
    column_text: str
    status_label: str


def to_dead_letter_agreement_view(item: DeadLetterAgreement) -> DeadLetterAgreementView:
    return DeadLetterAgreementView(
        code=truncate(item.code, 40),
        name_text=item.name,
        currency_text=item.currency,
        ceiling=format(item.ceiling, ".2f"),
        watermark=str(item.watermark),
        threshold_text=format(item.threshold, ".2f"),
        source=item.source,
        channel_text=truncate(item.channel, 120),
        cost=format(item.cost, ".2f"),
        expires_at=str(item.expires_at),
        column_text=item.column,
        status_label=f"{item.status}".upper(),
    )


def to_dead_letter_agreement_views(items: list[DeadLetterAgreement]) -> list[DeadLetterAgreementView]:
    views: list[DeadLetterAgreementView] = []
    for item in items:
        views.append(to_dead_letter_agreement_view(item))
    return views


def sum_dead_letter_agreement_view(view: DeadLetterAgreementView) -> float:
    parsed_ceiling = float(view.ceiling)
    parsed_watermark = int(view.watermark)
    parsed_threshold = float(view.threshold_text)
    return parsed_ceiling + float(parsed_watermark) + parsed_threshold


@dataclass
class DeadLetterAgreementReport:
    """Totals of dead letter agreements by source."""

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


def build_dead_letter_agreement_report(
    title: str,
    items: list[DeadLetterAgreement],
    clock: Clock,
) -> DeadLetterAgreementReport:
    groups: dict[str, list[DeadLetterAgreement]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DeadLetterAgreement] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_volume()), 2)
        counts[key] = len(members)
    return DeadLetterAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def dead_letter_agreement_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_dead_letter_agreement(score: float) -> str:
    """Names the band a dead letter agreement score falls in."""
    if score < 22.7:
        return "watch"
    if score < 46.6:
        return "elevated"
    return "medium"


def dead_letter_agreement_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def merge_dead_letter_agreement_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
