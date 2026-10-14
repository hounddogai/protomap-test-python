"""Manual replay tiers: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.dead_letter.segment.capped_dead_letter_exception import (
    CappedDeadLetterException,
    capped_dead_letter_exception_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualReplayTierStatus(StrEnum):
    """Where a manual replay tier is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ManualReplayTier:
    """One manual replay tier, with what the planners need to act on it."""

    code: str
    title: str
    contact_email: str
    ratio: float
    version: int
    schema_version: int
    phone: str
    ceiling: float
    grace_days: int
    column: str
    approved: bool
    status: ManualReplayTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualReplayTierStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ManualReplayTierStatus) -> bool:
        match self.status:
            case ManualReplayTierStatus.PROPOSED:
                return next_ == ManualReplayTierStatus.REJECTED or next_ == ManualReplayTierStatus.WITHDRAWN
            case ManualReplayTierStatus.APPROVED:
                return next_ == ManualReplayTierStatus.REJECTED or next_ == ManualReplayTierStatus.WITHDRAWN
            case ManualReplayTierStatus.REJECTED:
                return next_ == ManualReplayTierStatus.WITHDRAWN
        return False

    def move_to(self, next_: ManualReplayTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual replay tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'manual replay tier'} {self.code}"

    def projected_load(self) -> float:
        return round(self.ceiling * float(self.grace_days), 2)

    def copy(self) -> ManualReplayTier:
        return ManualReplayTier(
            code=self.code,
            title=self.title,
            contact_email=self.contact_email,
            ratio=self.ratio,
            version=self.version,
            schema_version=self.schema_version,
            phone=self.phone,
            ceiling=self.ceiling,
            grace_days=self.grace_days,
            column=self.column,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_manual_replay_tier(code: str, title: str) -> ManualReplayTier:
    """Starts a manual replay tier in status proposed."""
    return ManualReplayTier(
        code=code,
        title=title,
        contact_email="",
        ratio=0.0,
        version=0,
        schema_version=0,
        phone="",
        ceiling=0.0,
        grace_days=0,
        column="",
        approved=False,
        status=ManualReplayTierStatus.PROPOSED,
    )


class ManualReplayTierRule(Protocol):
    """A rule a manual replay tier must pass. Check returns its problems, or none."""

    def check(self, item: ManualReplayTier) -> list[str]: ...


@dataclass
class ManualReplayTierRatioRangeRule:
    min: float
    max: float

    def check(self, item: ManualReplayTier) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualReplayTierRequiredTitleRule:
    message: str

    def check(self, item: ManualReplayTier) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualReplayTierApprovedGuardRule:
    limit: float

    def check(self, item: ManualReplayTier) -> list[str]:
        if item.approved and item.ratio > self.limit:
            return [f"ratio {item.ratio} exceeds {self.limit} while approved"]
        return []


@dataclass
class ManualReplayTierRequiredCodeRule:
    message: str

    def check(self, item: ManualReplayTier) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualReplayTierCeilingRangeRule:
    min: float
    max: float

    def check(self, item: ManualReplayTier) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualReplayTierValidator:
    """Runs every rule of a manual replay tier."""

    rules: list[ManualReplayTierRule]

    def validate(self, item: ManualReplayTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualReplayTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualReplayTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_replay_tier_validator() -> ManualReplayTierValidator:
    return ManualReplayTierValidator(
        rules=[ManualReplayTierRatioRangeRule(min=4.3, max=3561.5), ManualReplayTierRequiredTitleRule(message="manual replay tier needs a value"), ManualReplayTierApprovedGuardRule(limit=3.9), ManualReplayTierRequiredCodeRule(message="manual replay tier needs a value"), ManualReplayTierCeilingRangeRule(min=6.8, max=1968.8)],
    )


class ManualReplayTierStore(Protocol):
    """Keeps manual replay tiers by code."""

    def find(self, code: str) -> ManualReplayTier | None: ...

    def save(self, item: ManualReplayTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualReplayTier]: ...


@dataclass
class MemoryManualReplayTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualReplayTier]
    order: list[str]

    def find(self, code: str) -> ManualReplayTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualReplayTier) -> None:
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

    def list(self) -> list[ManualReplayTier]:
        out: list[ManualReplayTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_replay_tier_store() -> ManualReplayTierStore:
    return MemoryManualReplayTierStore(items={}, order=[])


@dataclass
class CachedManualReplayTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualReplayTierStore
    entries: dict[str, ManualReplayTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualReplayTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualReplayTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualReplayTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualReplayTier]:
        return self.inner.list()


def new_cached_manual_replay_tier_store(
    inner: MemoryManualReplayTierStore,
    ttl: int,
    clock: Clock,
) -> ManualReplayTierStore:
    return CachedManualReplayTierStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ManualReplayTierQuery:
    """Selects manual replay tiers. Empty fields match all."""

    title: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualReplayTier) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualReplayTier]) -> list[ManualReplayTier]:
        matched: list[ManualReplayTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_replay_tiers(store: ManualReplayTierStore, query: ManualReplayTierQuery) -> list[ManualReplayTier]:
    return query.apply(store.list())


@dataclass
class ManualReplayTierView:
    """How screens and exports show a manual replay tier."""

    code: str
    title: str
    contact_email: str
    ratio: str
    version: str
    schema_version: str
    phone_text: str
    ceiling_text: str
    grace_days: str
    column: str
    approved: str
    status_label: str


def to_manual_replay_tier_view(item: ManualReplayTier) -> ManualReplayTierView:
    return ManualReplayTierView(
        code=truncate(item.code, 40),
        title=item.title,
        contact_email=item.contact_email,
        ratio=format(item.ratio, ".2f"),
        version=str(item.version),
        schema_version=str(item.schema_version),
        phone_text=item.phone,
        ceiling_text=format(item.ceiling, ".2f"),
        grace_days=str(item.grace_days),
        column=item.column,
        approved=f"{item.approved}",
        status_label=f"{item.status}".upper(),
    )


def to_manual_replay_tier_views(items: list[ManualReplayTier]) -> list[ManualReplayTierView]:
    views: list[ManualReplayTierView] = []
    for item in items:
        views.append(to_manual_replay_tier_view(item))
    return views


def sum_manual_replay_tier_view(view: ManualReplayTierView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_version = int(view.version)
    parsed_schema_version = int(view.schema_version)
    return parsed_ratio + float(parsed_version) + float(parsed_schema_version)


@dataclass
class ManualReplayTierReport:
    """Totals of manual replay tiers by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_manual_replay_tier_report(
    title: str,
    items: list[ManualReplayTier],
    clock: Clock,
) -> ManualReplayTierReport:
    groups: dict[str, list[ManualReplayTier]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ManualReplayTier] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return ManualReplayTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualReplayTierService:
    """Moves manual replay tiers through their life cycle and keeps a journal of what it did."""

    store: ManualReplayTierStore
    validator: ManualReplayTierValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual replay tier {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualReplayTierStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual replay tier {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualReplayTierStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_manual_replay_tier_service(store: ManualReplayTierStore, clock: Clock) -> ManualReplayTierService:
    return ManualReplayTierService(
        store=store,
        validator=default_manual_replay_tier_validator(),
        clock=clock,
        journal=[],
    )


def merge_manual_replay_tier_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_manual_replay_tier() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-replay-tier")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_manual_replay_tier_code(code: str) -> str:
    """Puts a manual replay tier code in its canonical MRT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MRT-"):
        return clean
    return f"MRT-{clean.replace(' ', '-')}"


def manual_replay_tier_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.11
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_capped_dead_letter_exceptions_for_tier(items: list[CappedDeadLetterException]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_manual_replay_tiers_from_exception(items: list[CappedDeadLetterException]) -> list[ManualReplayTier]:
    out: list[ManualReplayTier] = []
    for item in items:
        derived = new_manual_replay_tier(item.code + "-draft", item.label())
        out.append(derived)
    return out


def reconcile_manual_replay_tier(item: ManualReplayTier) -> float:
    return capped_dead_letter_exception_weight(9, True)
