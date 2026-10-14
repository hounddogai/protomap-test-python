"""Chargeback tiers: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ChargebackTierStatus(StrEnum):
    """Where a chargeback tier is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ChargebackTier:
    """One chargeback tier, with what the planners need to act on it."""

    code: str
    label: str
    active: bool
    floor_value: float
    job_id: str
    weight: float
    column: str
    status: ChargebackTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ChargebackTierStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ChargebackTierStatus) -> bool:
        match self.status:
            case ChargebackTierStatus.DRAFT:
                return next_ == ChargebackTierStatus.CLOSED
            case ChargebackTierStatus.PENDING:
                match next_:
                    case ChargebackTierStatus.ACTIVE | ChargebackTierStatus.SUSPENDED:
                        return True
                return False
            case ChargebackTierStatus.ACTIVE:
                match next_:
                    case ChargebackTierStatus.SUSPENDED:
                        return True
                return False
            case ChargebackTierStatus.SUSPENDED:
                match next_:
                    case ChargebackTierStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ChargebackTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"chargeback tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'chargeback tier'} {self.code}"

    def weighted_load(self) -> float:
        return round(self.floor_value - self.weight, 2)

    def copy(self) -> ChargebackTier:
        return ChargebackTier(
            code=self.code,
            label=self.label,
            active=self.active,
            floor_value=self.floor_value,
            job_id=self.job_id,
            weight=self.weight,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_chargeback_tier(code: str, label: str) -> ChargebackTier:
    """Starts a chargeback tier in status draft."""
    return ChargebackTier(
        code=code,
        label=label,
        active=False,
        floor_value=0.0,
        job_id="",
        weight=0.0,
        column="",
        status=ChargebackTierStatus.DRAFT,
    )


class ChargebackTierRule(Protocol):
    """A rule a chargeback tier must pass. Check returns its problems, or none."""

    def check(self, item: ChargebackTier) -> list[str]: ...


@dataclass
class ChargebackTierJobIdLengthRule:
    max_length: int

    def check(self, item: ChargebackTier) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ChargebackTierAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ChargebackTier) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class ChargebackTierRequiredCodeRule:
    message: str

    def check(self, item: ChargebackTier) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ChargebackTierRequiredJobIdRule:
    message: str

    def check(self, item: ChargebackTier) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ChargebackTierCodeLengthRule:
    max_length: int

    def check(self, item: ChargebackTier) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ChargebackTierCodePrefixRule:
    prefix: str

    def check(self, item: ChargebackTier) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ChargebackTierValidator:
    """Runs every rule of a chargeback tier."""

    rules: list[ChargebackTierRule]

    def validate(self, item: ChargebackTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ChargebackTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ChargebackTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_chargeback_tier_validator() -> ChargebackTierValidator:
    return ChargebackTierValidator(
        rules=[ChargebackTierJobIdLengthRule(max_length=120), ChargebackTierAllowedCodeRule(allowed=["default", "weighted"]), ChargebackTierRequiredCodeRule(message="chargeback tier needs this field"), ChargebackTierRequiredJobIdRule(message="chargeback tier needs an entry"), ChargebackTierCodeLengthRule(max_length=64), ChargebackTierCodePrefixRule(prefix="REF")],
    )


class ChargebackTierStore(Protocol):
    """Keeps chargeback tiers by code."""

    def find(self, code: str) -> ChargebackTier | None: ...

    def save(self, item: ChargebackTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ChargebackTier]: ...


@dataclass
class MemoryChargebackTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ChargebackTier]
    order: list[str]

    def find(self, code: str) -> ChargebackTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ChargebackTier) -> None:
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

    def list(self) -> list[ChargebackTier]:
        out: list[ChargebackTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_chargeback_tier_store() -> ChargebackTierStore:
    return MemoryChargebackTierStore(items={}, order=[])


@dataclass
class CachedChargebackTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryChargebackTierStore
    entries: dict[str, ChargebackTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ChargebackTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ChargebackTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ChargebackTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ChargebackTier]:
        return self.inner.list()


def new_cached_chargeback_tier_store(
    inner: MemoryChargebackTierStore,
    ttl: int,
    clock: Clock,
) -> ChargebackTierStore:
    return CachedChargebackTierStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ChargebackTierQuery:
    """Selects chargeback tiers. Empty fields match all."""

    label: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: ChargebackTier) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ChargebackTier]) -> list[ChargebackTier]:
        matched: list[ChargebackTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_chargeback_tiers(store: ChargebackTierStore, query: ChargebackTierQuery) -> list[ChargebackTier]:
    return query.apply(store.list())


@dataclass
class ChargebackTierView:
    """How screens and exports show a chargeback tier."""

    code_text: str
    label_text: str
    active: str
    floor_value: str
    job_id: str
    weight: str
    column: str
    status_label: str


def to_chargeback_tier_view(item: ChargebackTier) -> ChargebackTierView:
    return ChargebackTierView(
        code_text=truncate(item.code, 80),
        label_text=item.label,
        active=f"{item.active}",
        floor_value=format(item.floor_value, ".2f"),
        job_id=item.job_id,
        weight=format(item.weight, ".2f"),
        column=item.column,
        status_label=f"{item.status}".upper(),
    )


def to_chargeback_tier_views(items: list[ChargebackTier]) -> list[ChargebackTierView]:
    views: list[ChargebackTierView] = []
    for item in items:
        views.append(to_chargeback_tier_view(item))
    return views


def sum_chargeback_tier_view(view: ChargebackTierView) -> float:
    parsed_floor_value = float(view.floor_value)
    parsed_weight = float(view.weight)
    return parsed_floor_value + parsed_weight


@dataclass
class ChargebackTierReport:
    """Totals of chargeback tiers by label."""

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


def build_chargeback_tier_report(title: str, items: list[ChargebackTier], clock: Clock) -> ChargebackTierReport:
    groups: dict[str, list[ChargebackTier]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ChargebackTier] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_load()), 2)
        counts[key] = len(members)
    return ChargebackTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ChargebackTierService:
    """Moves chargeback tiers through their life cycle and keeps a journal of what it did."""

    store: ChargebackTierStore
    validator: ChargebackTierValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"chargeback tier {code} not found")
        self.validator.require_valid(item)
        item.move_to(ChargebackTierStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"chargeback tier {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ChargebackTierStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_chargeback_tier_service(store: ChargebackTierStore, clock: Clock) -> ChargebackTierService:
    return ChargebackTierService(
        store=store,
        validator=default_chargeback_tier_validator(),
        clock=clock,
        journal=[],
    )


def merge_chargeback_tier_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_chargeback_tier(score: float) -> str:
    """Names the band a chargeback tier score falls in."""
    if score < 2.8:
        return "minimal"
    if score < 8.0:
        return "medium"
    if score < 25.5:
        return "high"
    if score < 79.7:
        return "low"
    return "ok"


def normalize_chargeback_tier_code(code: str) -> str:
    """Puts a chargeback tier code in its canonical CT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CT-"):
        return clean
    return f"CT-{clean.replace(' ', '-')}"
