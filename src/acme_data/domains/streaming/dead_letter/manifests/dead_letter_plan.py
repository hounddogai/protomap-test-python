"""Dead letter plans: the record, its validation rules, stores, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.partition_plan.quota.partition_plan_profile import partition_plan_profile_bucket
from acme_data.domains.streaming.partition_plan.quota.partition_plan_rollup import PartitionPlanRollup
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DeadLetterPlanStatus(StrEnum):
    """Where a dead letter plan is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DeadLetterPlan:
    """One dead letter plan, with what the planners need to act on it."""

    code: str
    name: str
    sequence: int
    floor_value: float
    sample_rate: float
    contact_email: str
    owner_id: str
    version: int
    schema_version: int
    partition: str
    status: DeadLetterPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeadLetterPlanStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DeadLetterPlanStatus) -> bool:
        match self.status:
            case DeadLetterPlanStatus.REQUESTED:
                return next_ == DeadLetterPlanStatus.GRANTED
            case DeadLetterPlanStatus.GRANTED:
                match next_:
                    case DeadLetterPlanStatus.REVOKED | DeadLetterPlanStatus.EXPIRED:
                        return True
                return False
            case DeadLetterPlanStatus.REVOKED:
                return next_ == DeadLetterPlanStatus.EXPIRED
        return False

    def move_to(self, next_: DeadLetterPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dead letter plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'dead letter plan'} {self.code}"

    def projected_load(self) -> float:
        return round(float(self.schema_version) * float(self.version), 2)

    def copy(self) -> DeadLetterPlan:
        return DeadLetterPlan(
            code=self.code,
            name=self.name,
            sequence=self.sequence,
            floor_value=self.floor_value,
            sample_rate=self.sample_rate,
            contact_email=self.contact_email,
            owner_id=self.owner_id,
            version=self.version,
            schema_version=self.schema_version,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_dead_letter_plan(code: str, name: str) -> DeadLetterPlan:
    """Starts a dead letter plan in status requested."""
    return DeadLetterPlan(
        code=code,
        name=name,
        sequence=0,
        floor_value=0.0,
        sample_rate=0.0,
        contact_email="",
        owner_id="",
        version=0,
        schema_version=0,
        partition="",
        status=DeadLetterPlanStatus.REQUESTED,
    )


class DeadLetterPlanRule(Protocol):
    """A rule a dead letter plan must pass. Check returns its problems, or none."""

    def check(self, item: DeadLetterPlan) -> list[str]: ...


@dataclass
class DeadLetterPlanCodeLengthRule:
    max_length: int

    def check(self, item: DeadLetterPlan) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeadLetterPlanSequenceRangeRule:
    min: int
    max: int

    def check(self, item: DeadLetterPlan) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class DeadLetterPlanRequiredNameRule:
    message: str

    def check(self, item: DeadLetterPlan) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class DeadLetterPlanValidator:
    """Runs every rule of a dead letter plan."""

    rules: list[DeadLetterPlanRule]

    def validate(self, item: DeadLetterPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DeadLetterPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeadLetterPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dead_letter_plan_validator() -> DeadLetterPlanValidator:
    return DeadLetterPlanValidator(
        rules=[DeadLetterPlanCodeLengthRule(max_length=120), DeadLetterPlanSequenceRangeRule(min=16, max=64), DeadLetterPlanRequiredNameRule(message="dead letter plan needs a value")],
    )


class DeadLetterPlanStore(Protocol):
    """Keeps dead letter plans by code."""

    def find(self, code: str) -> DeadLetterPlan | None: ...

    def save(self, item: DeadLetterPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeadLetterPlan]: ...


@dataclass
class MemoryDeadLetterPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeadLetterPlan]
    order: list[str]

    def find(self, code: str) -> DeadLetterPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeadLetterPlan) -> None:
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

    def list(self) -> list[DeadLetterPlan]:
        out: list[DeadLetterPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dead_letter_plan_store() -> DeadLetterPlanStore:
    return MemoryDeadLetterPlanStore(items={}, order=[])


@dataclass
class CachedDeadLetterPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeadLetterPlanStore
    entries: dict[str, DeadLetterPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeadLetterPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeadLetterPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeadLetterPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeadLetterPlan]:
        return self.inner.list()


def new_cached_dead_letter_plan_store(
    inner: MemoryDeadLetterPlanStore,
    ttl: int,
    clock: Clock,
) -> DeadLetterPlanStore:
    return CachedDeadLetterPlanStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DeadLetterPlanQuery:
    """Selects dead letter plans. Empty fields match all."""

    name: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: DeadLetterPlan) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeadLetterPlan]) -> list[DeadLetterPlan]:
        matched: list[DeadLetterPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dead_letter_plans(store: DeadLetterPlanStore, query: DeadLetterPlanQuery) -> list[DeadLetterPlan]:
    return query.apply(store.list())


@dataclass
class DeadLetterPlanReport:
    """Totals of dead letter plans by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_dead_letter_plan_report(title: str, items: list[DeadLetterPlan], clock: Clock) -> DeadLetterPlanReport:
    groups: dict[str, list[DeadLetterPlan]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DeadLetterPlan] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return DeadLetterPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_dead_letter_plan_code(code: str) -> str:
    """Puts a dead letter plan code in its canonical DLP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DLP-"):
        return clean
    return f"DLP-{clean.replace(' ', '-')}"


def merge_dead_letter_plan_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def dead_letter_plan_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 96323.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 96323.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_partition_plan_rollups_for_plan(items: list[PartitionPlanRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_dead_letter_plans_from_rollup(items: list[PartitionPlanRollup]) -> list[DeadLetterPlan]:
    out: list[DeadLetterPlan] = []
    for item in items:
        derived = new_dead_letter_plan(item.code + "-next", item.label())
        out.append(derived)
    return out


def split_dead_letter_plan(item: DeadLetterPlan) -> str:
    return partition_plan_profile_bucket(item.projected_load())
