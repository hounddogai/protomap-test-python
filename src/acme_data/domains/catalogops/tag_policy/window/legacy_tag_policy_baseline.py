"""Legacy tag policy baselines: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyTagPolicyBaselineStatus(StrEnum):
    """Where a legacy tag policy baseline is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LegacyTagPolicyBaseline:
    """A legacy tag policy baseline as the tag policy team keeps it."""

    code: str
    label: str
    capacity: int
    ceiling: float
    summary: str
    notes: str
    priority: int
    schema_version: int
    starts_at: int
    status: LegacyTagPolicyBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyTagPolicyBaselineStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LegacyTagPolicyBaselineStatus) -> bool:
        match self.status:
            case LegacyTagPolicyBaselineStatus.PROPOSED:
                return next_ == LegacyTagPolicyBaselineStatus.WITHDRAWN
            case LegacyTagPolicyBaselineStatus.APPROVED:
                match next_:
                    case LegacyTagPolicyBaselineStatus.REJECTED:
                        return True
                return False
            case LegacyTagPolicyBaselineStatus.REJECTED:
                match next_:
                    case LegacyTagPolicyBaselineStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyTagPolicyBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy tag policy baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def projected_value(self) -> float:
        return round(float(self.schema_version) * float(self.capacity), 2)

    def copy(self) -> LegacyTagPolicyBaseline:
        return LegacyTagPolicyBaseline(
            code=self.code,
            label=self.label,
            capacity=self.capacity,
            ceiling=self.ceiling,
            summary=self.summary,
            notes=self.notes,
            priority=self.priority,
            schema_version=self.schema_version,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_legacy_tag_policy_baseline(code: str, label: str) -> LegacyTagPolicyBaseline:
    """Starts a legacy tag policy baseline in status proposed."""
    return LegacyTagPolicyBaseline(
        code=code,
        label=label,
        capacity=0,
        ceiling=0.0,
        summary="",
        notes="",
        priority=0,
        schema_version=0,
        starts_at=0,
        status=LegacyTagPolicyBaselineStatus.PROPOSED,
    )


class LegacyTagPolicyBaselineRule(Protocol):
    """A rule a legacy tag policy baseline must pass. Check returns its problems, or none."""

    def check(self, item: LegacyTagPolicyBaseline) -> list[str]: ...


@dataclass
class LegacyTagPolicyBaselineCodePrefixRule:
    prefix: str

    def check(self, item: LegacyTagPolicyBaseline) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyTagPolicyBaselineCeilingRangeRule:
    min: float
    max: float

    def check(self, item: LegacyTagPolicyBaseline) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyTagPolicyBaselineSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: LegacyTagPolicyBaseline) -> list[str]:
        value = item.schema_version
        if value < self.min or value > self.max:
            return [f"schema version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyTagPolicyBaselineCodeLengthRule:
    max_length: int

    def check(self, item: LegacyTagPolicyBaseline) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyTagPolicyBaselineNotesLengthRule:
    max_length: int

    def check(self, item: LegacyTagPolicyBaseline) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyTagPolicyBaselineValidator:
    """Runs every rule of a legacy tag policy baseline."""

    rules: list[LegacyTagPolicyBaselineRule]

    def validate(self, item: LegacyTagPolicyBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyTagPolicyBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyTagPolicyBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_tag_policy_baseline_validator() -> LegacyTagPolicyBaselineValidator:
    return LegacyTagPolicyBaselineValidator(
        rules=[LegacyTagPolicyBaselineCodePrefixRule(prefix="REF"), LegacyTagPolicyBaselineCeilingRangeRule(min=3.1, max=1680.4), LegacyTagPolicyBaselineSchemaVersionRangeRule(min=80, max=86400), LegacyTagPolicyBaselineCodeLengthRule(max_length=64), LegacyTagPolicyBaselineNotesLengthRule(max_length=64)],
    )


class LegacyTagPolicyBaselineStore(Protocol):
    """Keeps legacy tag policy baselines by code."""

    def find(self, code: str) -> LegacyTagPolicyBaseline | None: ...

    def save(self, item: LegacyTagPolicyBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyTagPolicyBaseline]: ...


@dataclass
class MemoryLegacyTagPolicyBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyTagPolicyBaseline]
    order: list[str]

    def find(self, code: str) -> LegacyTagPolicyBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyTagPolicyBaseline) -> None:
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

    def list(self) -> list[LegacyTagPolicyBaseline]:
        out: list[LegacyTagPolicyBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_tag_policy_baseline_store() -> LegacyTagPolicyBaselineStore:
    return MemoryLegacyTagPolicyBaselineStore(items={}, order=[])


@dataclass
class CachedLegacyTagPolicyBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyTagPolicyBaselineStore
    entries: dict[str, LegacyTagPolicyBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyTagPolicyBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyTagPolicyBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyTagPolicyBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyTagPolicyBaseline]:
        return self.inner.list()


def new_cached_legacy_tag_policy_baseline_store(
    inner: MemoryLegacyTagPolicyBaselineStore,
    ttl: int,
    clock: Clock,
) -> LegacyTagPolicyBaselineStore:
    return CachedLegacyTagPolicyBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyTagPolicyBaselineQuery:
    """Selects legacy tag policy baselines. Empty fields match all."""

    label: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyTagPolicyBaseline) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyTagPolicyBaseline]) -> list[LegacyTagPolicyBaseline]:
        matched: list[LegacyTagPolicyBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_tag_policy_baselines(
    store: LegacyTagPolicyBaselineStore,
    query: LegacyTagPolicyBaselineQuery,
) -> list[LegacyTagPolicyBaseline]:
    return query.apply(store.list())


@dataclass
class LegacyTagPolicyBaselineReport:
    """Totals of legacy tag policy baselines by label."""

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


def build_legacy_tag_policy_baseline_report(
    title: str,
    items: list[LegacyTagPolicyBaseline],
    clock: Clock,
) -> LegacyTagPolicyBaselineReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return LegacyTagPolicyBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LegacyTagPolicyBaselineManager:
    """Moves legacy tag policy baselines through their life cycle and keeps a journal of what it did."""

    store: LegacyTagPolicyBaselineStore
    validator: LegacyTagPolicyBaselineValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy tag policy baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyTagPolicyBaselineStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy tag policy baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyTagPolicyBaselineStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_legacy_tag_policy_baseline_manager(
    store: LegacyTagPolicyBaselineStore,
    clock: Clock,
) -> LegacyTagPolicyBaselineManager:
    return LegacyTagPolicyBaselineManager(
        store=store,
        validator=default_legacy_tag_policy_baseline_validator(),
        clock=clock,
        journal=[],
    )


def legacy_tag_policy_baseline_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.72
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def legacy_tag_policy_baseline_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 18083.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 18083.0:
            break
        spent += amount
        accepted += 1
    return accepted
