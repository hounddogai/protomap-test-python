"""Manual variant groups: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualVariantGroupStatus(StrEnum):
    """Where a manual variant group is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ManualVariantGroup:
    """One manual variant group, with what the planners need to act on it."""

    code: str
    title: str
    starts_at: int
    retries: int
    notes: str
    external_ref: str
    grace_days: int
    ratio: float
    approved: bool
    status: ManualVariantGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualVariantGroupStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ManualVariantGroupStatus) -> bool:
        match self.status:
            case ManualVariantGroupStatus.NEW:
                match next_:
                    case ManualVariantGroupStatus.QUEUED:
                        return True
                return False
            case ManualVariantGroupStatus.QUEUED:
                return next_ == ManualVariantGroupStatus.RUNNING or next_ == ManualVariantGroupStatus.FAILED
            case ManualVariantGroupStatus.RUNNING:
                match next_:
                    case ManualVariantGroupStatus.FAILED:
                        return True
                return False
            case ManualVariantGroupStatus.DONE:
                return next_ == ManualVariantGroupStatus.FAILED
        return False

    def move_to(self, next_: ManualVariantGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual variant group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_total(self) -> float:
        return round(float(self.retries) * self.ratio, 2)

    def copy(self) -> ManualVariantGroup:
        return ManualVariantGroup(
            code=self.code,
            title=self.title,
            starts_at=self.starts_at,
            retries=self.retries,
            notes=self.notes,
            external_ref=self.external_ref,
            grace_days=self.grace_days,
            ratio=self.ratio,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_manual_variant_group(code: str, title: str) -> ManualVariantGroup:
    """Starts a manual variant group in status new."""
    return ManualVariantGroup(
        code=code,
        title=title,
        starts_at=0,
        retries=0,
        notes="",
        external_ref="",
        grace_days=0,
        ratio=0.0,
        approved=False,
        status=ManualVariantGroupStatus.NEW,
    )


class ManualVariantGroupRule(Protocol):
    """A rule a manual variant group must pass. Check returns its problems, or none."""

    def check(self, item: ManualVariantGroup) -> list[str]: ...


@dataclass
class ManualVariantGroupRequiredCodeRule:
    message: str

    def check(self, item: ManualVariantGroup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualVariantGroupRequiredTitleRule:
    message: str

    def check(self, item: ManualVariantGroup) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualVariantGroupExternalRefLengthRule:
    max_length: int

    def check(self, item: ManualVariantGroup) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualVariantGroupCodePrefixRule:
    prefix: str

    def check(self, item: ManualVariantGroup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualVariantGroupValidator:
    """Runs every rule of a manual variant group."""

    rules: list[ManualVariantGroupRule]

    def validate(self, item: ManualVariantGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualVariantGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualVariantGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_variant_group_validator() -> ManualVariantGroupValidator:
    return ManualVariantGroupValidator(
        rules=[ManualVariantGroupRequiredCodeRule(message="manual variant group needs this field"), ManualVariantGroupRequiredTitleRule(message="manual variant group needs this field"), ManualVariantGroupExternalRefLengthRule(max_length=80), ManualVariantGroupCodePrefixRule(prefix="X")],
    )


class ManualVariantGroupStore(Protocol):
    """Keeps manual variant groups by code."""

    def find(self, code: str) -> ManualVariantGroup | None: ...

    def save(self, item: ManualVariantGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualVariantGroup]: ...


@dataclass
class MemoryManualVariantGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualVariantGroup]
    order: list[str]

    def find(self, code: str) -> ManualVariantGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualVariantGroup) -> None:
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

    def list(self) -> list[ManualVariantGroup]:
        out: list[ManualVariantGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_variant_group_store() -> ManualVariantGroupStore:
    return MemoryManualVariantGroupStore(items={}, order=[])


@dataclass
class CachedManualVariantGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualVariantGroupStore
    entries: dict[str, ManualVariantGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualVariantGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualVariantGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualVariantGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualVariantGroup]:
        return self.inner.list()


def new_cached_manual_variant_group_store(
    inner: MemoryManualVariantGroupStore,
    ttl: int,
    clock: Clock,
) -> ManualVariantGroupStore:
    return CachedManualVariantGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualVariantGroupQuery:
    """Selects manual variant groups. Empty fields match all."""

    title: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualVariantGroup) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualVariantGroup]) -> list[ManualVariantGroup]:
        matched: list[ManualVariantGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_variant_groups(
    store: ManualVariantGroupStore,
    query: ManualVariantGroupQuery,
) -> list[ManualVariantGroup]:
    return query.apply(store.list())


@dataclass
class ManualVariantGroupReport:
    """Totals of manual variant groups by title."""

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


def build_manual_variant_group_report(
    title: str,
    items: list[ManualVariantGroup],
    clock: Clock,
) -> ManualVariantGroupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return ManualVariantGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualVariantGroupWorkflow:
    """Moves manual variant groups through their life cycle and keeps a journal of what it did."""

    store: ManualVariantGroupStore
    validator: ManualVariantGroupValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual variant group {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualVariantGroupStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual variant group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualVariantGroupStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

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


def new_manual_variant_group_workflow(store: ManualVariantGroupStore, clock: Clock) -> ManualVariantGroupWorkflow:
    return ManualVariantGroupWorkflow(
        store=store,
        validator=default_manual_variant_group_validator(),
        clock=clock,
        journal=[],
    )


def manual_variant_group_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 20528.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 20528.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_manual_variant_group_code(code: str) -> str:
    """Puts a manual variant group code in its canonical MVG- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MVG-"):
        return clean
    return f"MVG-{clean.replace(' ', '-')}"


def manual_variant_group_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
