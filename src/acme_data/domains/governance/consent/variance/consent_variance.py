"""Consent variances: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ConsentVarianceStatus(StrEnum):
    """Where a consent variance is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ConsentVariance:
    """One consent variance, with what the planners need to act on it."""

    code: str
    label: str
    threshold: float
    checksum: str
    amount: float
    timezone: str
    discount: float
    freshness_hours: int
    partition: str
    null_ratio: float
    status: ConsentVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsentVarianceStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ConsentVarianceStatus) -> bool:
        match self.status:
            case ConsentVarianceStatus.DRAFT:
                return next_ == ConsentVarianceStatus.PENDING
            case ConsentVarianceStatus.PENDING:
                match next_:
                    case ConsentVarianceStatus.ACTIVE | ConsentVarianceStatus.CLOSED:
                        return True
                return False
            case ConsentVarianceStatus.ACTIVE:
                match next_:
                    case ConsentVarianceStatus.CLOSED:
                        return True
                return False
            case ConsentVarianceStatus.SUSPENDED:
                return next_ == ConsentVarianceStatus.CLOSED
        return False

    def move_to(self, next_: ConsentVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consent variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def adjusted_total(self) -> float:
        return round(self.discount - self.amount, 2)

    def copy(self) -> ConsentVariance:
        return ConsentVariance(
            code=self.code,
            label=self.label,
            threshold=self.threshold,
            checksum=self.checksum,
            amount=self.amount,
            timezone=self.timezone,
            discount=self.discount,
            freshness_hours=self.freshness_hours,
            partition=self.partition,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_consent_variance(code: str, label: str) -> ConsentVariance:
    """Starts a consent variance in status draft."""
    return ConsentVariance(
        code=code,
        label=label,
        threshold=0.0,
        checksum="",
        amount=0.0,
        timezone="",
        discount=0.0,
        freshness_hours=0,
        partition="",
        null_ratio=0.0,
        status=ConsentVarianceStatus.DRAFT,
    )


class ConsentVarianceRule(Protocol):
    """A rule a consent variance must pass. Check returns its problems, or none."""

    def check(self, item: ConsentVariance) -> list[str]: ...


@dataclass
class ConsentVarianceRequiredChecksumRule:
    message: str

    def check(self, item: ConsentVariance) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsentVarianceAllowedTimezoneRule:
    allowed: list[str]

    def check(self, item: ConsentVariance) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.timezone) in self.allowed:
            return [f"timezone {item.timezone} is expired"]
        return []


@dataclass
class ConsentVarianceTimezoneLengthRule:
    max_length: int

    def check(self, item: ConsentVariance) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsentVarianceThresholdRangeRule:
    min: float
    max: float

    def check(self, item: ConsentVariance) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ConsentVarianceRequiredCodeRule:
    message: str

    def check(self, item: ConsentVariance) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsentVarianceValidator:
    """Runs every rule of a consent variance."""

    rules: list[ConsentVarianceRule]

    def validate(self, item: ConsentVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ConsentVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsentVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consent_variance_validator() -> ConsentVarianceValidator:
    return ConsentVarianceValidator(
        rules=[ConsentVarianceRequiredChecksumRule(message="consent variance needs an entry"), ConsentVarianceAllowedTimezoneRule(allowed=["batched"]), ConsentVarianceTimezoneLengthRule(max_length=16), ConsentVarianceThresholdRangeRule(min=4.8, max=632.1), ConsentVarianceRequiredCodeRule(message="consent variance needs a value")],
    )


class ConsentVarianceStore(Protocol):
    """Keeps consent variances by code."""

    def find(self, code: str) -> ConsentVariance | None: ...

    def save(self, item: ConsentVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsentVariance]: ...


@dataclass
class MemoryConsentVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsentVariance]
    order: list[str]

    def find(self, code: str) -> ConsentVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsentVariance) -> None:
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

    def list(self) -> list[ConsentVariance]:
        out: list[ConsentVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consent_variance_store() -> ConsentVarianceStore:
    return MemoryConsentVarianceStore(items={}, order=[])


@dataclass
class CachedConsentVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsentVarianceStore
    entries: dict[str, ConsentVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsentVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsentVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsentVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsentVariance]:
        return self.inner.list()


def new_cached_consent_variance_store(
    inner: MemoryConsentVarianceStore,
    ttl: int,
    clock: Clock,
) -> ConsentVarianceStore:
    return CachedConsentVarianceStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConsentVarianceQuery:
    """Selects consent variances. Empty fields match all."""

    label: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: ConsentVariance) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsentVariance]) -> list[ConsentVariance]:
        matched: list[ConsentVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consent_variances(store: ConsentVarianceStore, query: ConsentVarianceQuery) -> list[ConsentVariance]:
    return query.apply(store.list())


@dataclass
class ConsentVarianceView:
    """How screens and exports show a consent variance."""

    code_text: str
    label: str
    threshold_text: str
    checksum_text: str
    amount: str
    timezone: str
    discount: str
    freshness_hours: str
    partition: str
    null_ratio: str
    status_label: str


def to_consent_variance_view(item: ConsentVariance) -> ConsentVarianceView:
    return ConsentVarianceView(
        code_text=item.code,
        label=truncate(item.label, 80),
        threshold_text=format(item.threshold, ".2f"),
        checksum_text=item.checksum,
        amount=format(item.amount, ".2f"),
        timezone=truncate(item.timezone, 120),
        discount=format(item.discount, ".2f"),
        freshness_hours=str(item.freshness_hours),
        partition=item.partition,
        null_ratio=format(item.null_ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_consent_variance_views(items: list[ConsentVariance]) -> list[ConsentVarianceView]:
    views: list[ConsentVarianceView] = []
    for item in items:
        views.append(to_consent_variance_view(item))
    return views


def sum_consent_variance_view(view: ConsentVarianceView) -> float:
    parsed_threshold = float(view.threshold_text)
    parsed_amount = float(view.amount)
    parsed_discount = float(view.discount)
    return parsed_threshold + parsed_amount + parsed_discount


@dataclass
class ConsentVarianceReport:
    """Totals of consent variances by label."""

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


def build_consent_variance_report(title: str, items: list[ConsentVariance], clock: Clock) -> ConsentVarianceReport:
    groups: dict[str, list[ConsentVariance]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ConsentVariance] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_total()), 2)
        counts[key] = len(members)
    return ConsentVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ConsentVarianceManager:
    """Moves consent variances through their life cycle and keeps a journal of what it did."""

    store: ConsentVarianceStore
    validator: ConsentVarianceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consent variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(ConsentVarianceStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consent variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ConsentVarianceStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_consent_variance_manager(store: ConsentVarianceStore, clock: Clock) -> ConsentVarianceManager:
    return ConsentVarianceManager(
        store=store,
        validator=default_consent_variance_validator(),
        clock=clock,
        journal=[],
    )


def merge_consent_variance_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def consent_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.91
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_consent_variance_code(code: str) -> str:
    """Puts a consent variance code in its canonical CV- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CV-"):
        return clean
    return f"CV-{clean.replace(' ', '-')}"


def consent_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60
