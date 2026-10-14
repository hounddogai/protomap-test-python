"""Purpose milestones: the record, its validation rules, stores, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.consent.preference.consent_preference import consent_preference_weight
from acme_data.domains.governance.consent.preference.consent_record import ConsentRecord
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PurposeMilestoneStatus(StrEnum):
    """Where a purpose milestone is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PurposeMilestone:
    """One purpose milestone, with what the planners need to act on it."""

    code: str
    name: str
    rate: float
    freshness_hours: int
    threshold: float
    status: PurposeMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PurposeMilestoneStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PurposeMilestoneStatus) -> bool:
        match self.status:
            case PurposeMilestoneStatus.NEW:
                match next_:
                    case PurposeMilestoneStatus.QUEUED | PurposeMilestoneStatus.DONE:
                        return True
                return False
            case PurposeMilestoneStatus.QUEUED:
                return next_ == PurposeMilestoneStatus.RUNNING or next_ == PurposeMilestoneStatus.FAILED
            case PurposeMilestoneStatus.RUNNING:
                return next_ == PurposeMilestoneStatus.DONE or next_ == PurposeMilestoneStatus.FAILED
            case PurposeMilestoneStatus.DONE:
                return next_ == PurposeMilestoneStatus.FAILED
        return False

    def move_to(self, next_: PurposeMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"purpose milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'purpose milestone'} {self.code}"

    def net_volume(self) -> float:
        return round(self.threshold + self.rate, 2)

    def copy(self) -> PurposeMilestone:
        return PurposeMilestone(
            code=self.code,
            name=self.name,
            rate=self.rate,
            freshness_hours=self.freshness_hours,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_purpose_milestone(code: str, name: str) -> PurposeMilestone:
    """Starts a purpose milestone in status new."""
    return PurposeMilestone(
        code=code,
        name=name,
        rate=0.0,
        freshness_hours=0,
        threshold=0.0,
        status=PurposeMilestoneStatus.NEW,
    )


class PurposeMilestoneRule(Protocol):
    """A rule a purpose milestone must pass. Check returns its problems, or none."""

    def check(self, item: PurposeMilestone) -> list[str]: ...


@dataclass
class PurposeMilestoneCodeLengthRule:
    max_length: int

    def check(self, item: PurposeMilestone) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PurposeMilestoneRequiredNameRule:
    message: str

    def check(self, item: PurposeMilestone) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PurposeMilestoneCodePrefixRule:
    prefix: str

    def check(self, item: PurposeMilestone) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PurposeMilestoneNameLengthRule:
    max_length: int

    def check(self, item: PurposeMilestone) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PurposeMilestoneRateRangeRule:
    min: float
    max: float

    def check(self, item: PurposeMilestone) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PurposeMilestoneRequiredCodeRule:
    message: str

    def check(self, item: PurposeMilestone) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PurposeMilestoneValidator:
    """Runs every rule of a purpose milestone."""

    rules: list[PurposeMilestoneRule]

    def validate(self, item: PurposeMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PurposeMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PurposeMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_purpose_milestone_validator() -> PurposeMilestoneValidator:
    return PurposeMilestoneValidator(
        rules=[PurposeMilestoneCodeLengthRule(max_length=255), PurposeMilestoneRequiredNameRule(message="purpose milestone needs a value"), PurposeMilestoneCodePrefixRule(prefix="REF"), PurposeMilestoneNameLengthRule(max_length=3600), PurposeMilestoneRateRangeRule(min=0.3, max=2973.4), PurposeMilestoneRequiredCodeRule(message="purpose milestone needs this field")],
    )


class PurposeMilestoneStore(Protocol):
    """Keeps purpose milestones by code."""

    def find(self, code: str) -> PurposeMilestone | None: ...

    def save(self, item: PurposeMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PurposeMilestone]: ...


@dataclass
class MemoryPurposeMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PurposeMilestone]
    order: list[str]

    def find(self, code: str) -> PurposeMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PurposeMilestone) -> None:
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

    def list(self) -> list[PurposeMilestone]:
        out: list[PurposeMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_purpose_milestone_store() -> PurposeMilestoneStore:
    return MemoryPurposeMilestoneStore(items={}, order=[])


@dataclass
class CachedPurposeMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPurposeMilestoneStore
    entries: dict[str, PurposeMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PurposeMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PurposeMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PurposeMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PurposeMilestone]:
        return self.inner.list()


def new_cached_purpose_milestone_store(
    inner: MemoryPurposeMilestoneStore,
    ttl: int,
    clock: Clock,
) -> PurposeMilestoneStore:
    return CachedPurposeMilestoneStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class PurposeMilestoneQuery:
    """Selects purpose milestones. Empty fields match all."""

    name: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: PurposeMilestone) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PurposeMilestone]) -> list[PurposeMilestone]:
        matched: list[PurposeMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_purpose_milestones(store: PurposeMilestoneStore, query: PurposeMilestoneQuery) -> list[PurposeMilestone]:
    return query.apply(store.list())


@dataclass
class PurposeMilestoneReport:
    """Totals of purpose milestones by name."""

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


def build_purpose_milestone_report(
    title: str,
    items: list[PurposeMilestone],
    clock: Clock,
) -> PurposeMilestoneReport:
    groups: dict[str, list[PurposeMilestone]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PurposeMilestone] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_volume()), 2)
        counts[key] = len(members)
    return PurposeMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_purpose_milestone_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def purpose_milestone_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def normalize_purpose_milestone_code(code: str) -> str:
    """Puts a purpose milestone code in its canonical PM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PM-"):
        return clean
    return f"PM-{clean.replace(' ', '-')}"


def probe_purpose_milestone() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("purpose-milestone")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_consent_records_for_milestone(items: list[ConsentRecord]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_purpose_milestones_from_record(items: list[ConsentRecord]) -> list[PurposeMilestone]:
    out: list[PurposeMilestone] = []
    for item in items:
        derived = new_purpose_milestone(item.code + "-copy", item.label())
        out.append(derived)
    return out


def match_purpose_milestone(item: PurposeMilestone) -> float:
    return consent_preference_weight(7, True)
