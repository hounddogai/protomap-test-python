"""Rolling join path milestones: the record, its validation rules, stores, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.join_path.checkpoint.capped_join_path_mapping import CappedJoinPathMapping
from acme_data.domains.semantic.join_path.checkpoint.rolling_join_path_checkpoint import (
    normalize_rolling_join_path_checkpoint_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingJoinPathMilestoneStatus(StrEnum):
    """Where a rolling join path milestone is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RollingJoinPathMilestone:
    """A rolling join path milestone. Its code is unique within a tenant."""

    code: str
    label: str
    ratio: float
    external_ref: str
    model_id: str
    sequence: int
    duration_minutes: int
    watermark: int
    bytes_scanned: int
    weight: float
    revision: int
    status: RollingJoinPathMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingJoinPathMilestoneStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RollingJoinPathMilestoneStatus) -> bool:
        match self.status:
            case RollingJoinPathMilestoneStatus.CREATED:
                match next_:
                    case RollingJoinPathMilestoneStatus.VALIDATED | RollingJoinPathMilestoneStatus.PUBLISHED:
                        return True
                return False
            case RollingJoinPathMilestoneStatus.VALIDATED:
                match next_:
                    case RollingJoinPathMilestoneStatus.PUBLISHED:
                        return True
                return False
            case RollingJoinPathMilestoneStatus.PUBLISHED:
                return next_ == RollingJoinPathMilestoneStatus.RETIRED
        return False

    def move_to(self, next_: RollingJoinPathMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling join path milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_exposure(self) -> float:
        return round(self.weight - float(self.watermark), 2)

    def copy(self) -> RollingJoinPathMilestone:
        return RollingJoinPathMilestone(
            code=self.code,
            label=self.label,
            ratio=self.ratio,
            external_ref=self.external_ref,
            model_id=self.model_id,
            sequence=self.sequence,
            duration_minutes=self.duration_minutes,
            watermark=self.watermark,
            bytes_scanned=self.bytes_scanned,
            weight=self.weight,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_rolling_join_path_milestone(code: str, label: str) -> RollingJoinPathMilestone:
    """Starts a rolling join path milestone in status created."""
    return RollingJoinPathMilestone(
        code=code,
        label=label,
        ratio=0.0,
        external_ref="",
        model_id="",
        sequence=0,
        duration_minutes=0,
        watermark=0,
        bytes_scanned=0,
        weight=0.0,
        revision=0,
        status=RollingJoinPathMilestoneStatus.CREATED,
    )


class RollingJoinPathMilestoneRule(Protocol):
    """A rule a rolling join path milestone must pass. Check returns its problems, or none."""

    def check(self, item: RollingJoinPathMilestone) -> list[str]: ...


@dataclass
class RollingJoinPathMilestoneSequenceRangeRule:
    min: int
    max: int

    def check(self, item: RollingJoinPathMilestone) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingJoinPathMilestoneLabelLengthRule:
    max_length: int

    def check(self, item: RollingJoinPathMilestone) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingJoinPathMilestoneExternalRefLengthRule:
    max_length: int

    def check(self, item: RollingJoinPathMilestone) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingJoinPathMilestoneValidator:
    """Runs every rule of a rolling join path milestone."""

    rules: list[RollingJoinPathMilestoneRule]

    def validate(self, item: RollingJoinPathMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingJoinPathMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingJoinPathMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_join_path_milestone_validator() -> RollingJoinPathMilestoneValidator:
    return RollingJoinPathMilestoneValidator(
        rules=[RollingJoinPathMilestoneSequenceRangeRule(min=80, max=120), RollingJoinPathMilestoneLabelLengthRule(max_length=1000), RollingJoinPathMilestoneExternalRefLengthRule(max_length=255)],
    )


class RollingJoinPathMilestoneStore(Protocol):
    """Keeps rolling join path milestones by code."""

    def find(self, code: str) -> RollingJoinPathMilestone | None: ...

    def save(self, item: RollingJoinPathMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingJoinPathMilestone]: ...


@dataclass
class MemoryRollingJoinPathMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingJoinPathMilestone]
    order: list[str]

    def find(self, code: str) -> RollingJoinPathMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingJoinPathMilestone) -> None:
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

    def list(self) -> list[RollingJoinPathMilestone]:
        out: list[RollingJoinPathMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_join_path_milestone_store() -> RollingJoinPathMilestoneStore:
    return MemoryRollingJoinPathMilestoneStore(items={}, order=[])


@dataclass
class CachedRollingJoinPathMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingJoinPathMilestoneStore
    entries: dict[str, RollingJoinPathMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingJoinPathMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingJoinPathMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingJoinPathMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingJoinPathMilestone]:
        return self.inner.list()


def new_cached_rolling_join_path_milestone_store(
    inner: MemoryRollingJoinPathMilestoneStore,
    ttl: int,
    clock: Clock,
) -> RollingJoinPathMilestoneStore:
    return CachedRollingJoinPathMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingJoinPathMilestoneQuery:
    """Selects rolling join path milestones. Empty fields match all."""

    label: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingJoinPathMilestone) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingJoinPathMilestone]) -> list[RollingJoinPathMilestone]:
        matched: list[RollingJoinPathMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_join_path_milestones(
    store: RollingJoinPathMilestoneStore,
    query: RollingJoinPathMilestoneQuery,
) -> list[RollingJoinPathMilestone]:
    return query.apply(store.list())


@dataclass
class RollingJoinPathMilestoneReport:
    """Totals of rolling join path milestones by label."""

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


def build_rolling_join_path_milestone_report(
    title: str,
    items: list[RollingJoinPathMilestone],
    clock: Clock,
) -> RollingJoinPathMilestoneReport:
    groups: dict[str, list[RollingJoinPathMilestone]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollingJoinPathMilestone] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_exposure()), 2)
        counts[key] = len(members)
    return RollingJoinPathMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RollingJoinPathMilestoneDesk:
    """Moves rolling join path milestones through their life cycle and keeps a journal of what it did."""

    store: RollingJoinPathMilestoneStore
    validator: RollingJoinPathMilestoneValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling join path milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingJoinPathMilestoneStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling join path milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingJoinPathMilestoneStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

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


def new_rolling_join_path_milestone_desk(
    store: RollingJoinPathMilestoneStore,
    clock: Clock,
) -> RollingJoinPathMilestoneDesk:
    return RollingJoinPathMilestoneDesk(
        store=store,
        validator=default_rolling_join_path_milestone_validator(),
        clock=clock,
        journal=[],
    )


def classify_rolling_join_path_milestone(score: float) -> str:
    """Names the band a rolling join path milestone score falls in."""
    if score < 17.6:
        return "elevated"
    if score < 18.1:
        return "low"
    if score < 60.5:
        return "critical"
    if score < 83.6:
        return "high"
    return "medium"


def rolling_join_path_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 46437.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 46437.0:
            break
        spent += amount
        accepted += 1
    return accepted


def rolling_join_path_milestone_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.53
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_capped_join_path_mappings_for_milestone(items: list[CappedJoinPathMapping]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_rolling_join_path_milestones_from_mapping(
    items: list[CappedJoinPathMapping],
) -> list[RollingJoinPathMilestone]:
    out: list[RollingJoinPathMilestone] = []
    for item in items:
        derived = new_rolling_join_path_milestone(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def project_rolling_join_path_milestone(item: RollingJoinPathMilestone) -> str:
    return normalize_rolling_join_path_checkpoint_code(item.code)
