"""Legacy certification groups: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyCertificationGroupStatus(StrEnum):
    """Where a legacy certification group is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LegacyCertificationGroup:
    """A legacy certification group as the certification team keeps it."""

    code: str
    label: str
    ratio: float
    amount: float
    row_count: int
    margin: float
    status: LegacyCertificationGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyCertificationGroupStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LegacyCertificationGroupStatus) -> bool:
        match self.status:
            case LegacyCertificationGroupStatus.PROPOSED:
                return next_ == LegacyCertificationGroupStatus.WITHDRAWN
            case LegacyCertificationGroupStatus.APPROVED:
                return next_ == LegacyCertificationGroupStatus.REJECTED
            case LegacyCertificationGroupStatus.REJECTED:
                return next_ == LegacyCertificationGroupStatus.WITHDRAWN
        return False

    def move_to(self, next_: LegacyCertificationGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy certification group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_exposure(self) -> float:
        return round(self.ratio - self.amount, 2)

    def copy(self) -> LegacyCertificationGroup:
        return LegacyCertificationGroup(
            code=self.code,
            label=self.label,
            ratio=self.ratio,
            amount=self.amount,
            row_count=self.row_count,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_legacy_certification_group(code: str, label: str) -> LegacyCertificationGroup:
    """Starts a legacy certification group in status proposed."""
    return LegacyCertificationGroup(
        code=code,
        label=label,
        ratio=0.0,
        amount=0.0,
        row_count=0,
        margin=0.0,
        status=LegacyCertificationGroupStatus.PROPOSED,
    )


class LegacyCertificationGroupRule(Protocol):
    """A rule a legacy certification group must pass. Check returns its problems, or none."""

    def check(self, item: LegacyCertificationGroup) -> list[str]: ...


@dataclass
class LegacyCertificationGroupRequiredCodeRule:
    message: str

    def check(self, item: LegacyCertificationGroup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyCertificationGroupMarginRangeRule:
    min: float
    max: float

    def check(self, item: LegacyCertificationGroup) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyCertificationGroupRowCountRangeRule:
    min: int
    max: int

    def check(self, item: LegacyCertificationGroup) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class LegacyCertificationGroupCodePrefixRule:
    prefix: str

    def check(self, item: LegacyCertificationGroup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyCertificationGroupValidator:
    """Runs every rule of a legacy certification group."""

    rules: list[LegacyCertificationGroupRule]

    def validate(self, item: LegacyCertificationGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyCertificationGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyCertificationGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_certification_group_validator() -> LegacyCertificationGroupValidator:
    return LegacyCertificationGroupValidator(
        rules=[LegacyCertificationGroupRequiredCodeRule(message="legacy certification group needs a value"), LegacyCertificationGroupMarginRangeRule(min=6.7, max=467.2), LegacyCertificationGroupRowCountRangeRule(min=64, max=3600), LegacyCertificationGroupCodePrefixRule(prefix="ACM")],
    )


class LegacyCertificationGroupStore(Protocol):
    """Keeps legacy certification groups by code."""

    def find(self, code: str) -> LegacyCertificationGroup | None: ...

    def save(self, item: LegacyCertificationGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyCertificationGroup]: ...


@dataclass
class MemoryLegacyCertificationGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyCertificationGroup]
    order: list[str]

    def find(self, code: str) -> LegacyCertificationGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyCertificationGroup) -> None:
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

    def list(self) -> list[LegacyCertificationGroup]:
        out: list[LegacyCertificationGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_certification_group_store() -> LegacyCertificationGroupStore:
    return MemoryLegacyCertificationGroupStore(items={}, order=[])


@dataclass
class CachedLegacyCertificationGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyCertificationGroupStore
    entries: dict[str, LegacyCertificationGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyCertificationGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyCertificationGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyCertificationGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyCertificationGroup]:
        return self.inner.list()


def new_cached_legacy_certification_group_store(
    inner: MemoryLegacyCertificationGroupStore,
    ttl: int,
    clock: Clock,
) -> LegacyCertificationGroupStore:
    return CachedLegacyCertificationGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyCertificationGroupQuery:
    """Selects legacy certification groups. Empty fields match all."""

    label: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyCertificationGroup) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyCertificationGroup]) -> list[LegacyCertificationGroup]:
        matched: list[LegacyCertificationGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_certification_groups(
    store: LegacyCertificationGroupStore,
    query: LegacyCertificationGroupQuery,
) -> list[LegacyCertificationGroup]:
    return query.apply(store.list())


@dataclass
class LegacyCertificationGroupReport:
    """Totals of legacy certification groups by label."""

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


def build_legacy_certification_group_report(
    title: str,
    items: list[LegacyCertificationGroup],
    clock: Clock,
) -> LegacyCertificationGroupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return LegacyCertificationGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LegacyCertificationGroupWorkflow:
    """Moves legacy certification groups through their life cycle and keeps a journal of what it did."""

    store: LegacyCertificationGroupStore
    validator: LegacyCertificationGroupValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy certification group {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyCertificationGroupStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy certification group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyCertificationGroupStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_legacy_certification_group_workflow(
    store: LegacyCertificationGroupStore,
    clock: Clock,
) -> LegacyCertificationGroupWorkflow:
    return LegacyCertificationGroupWorkflow(
        store=store,
        validator=default_legacy_certification_group_validator(),
        clock=clock,
        journal=[],
    )


def probe_legacy_certification_group() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-certification-group")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_legacy_certification_group_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def legacy_certification_group_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.7
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
