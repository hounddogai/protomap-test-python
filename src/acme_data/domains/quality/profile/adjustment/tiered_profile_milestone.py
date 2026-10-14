"""Tiered profile milestones: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredProfileMilestoneStatus(StrEnum):
    """Where a tiered profile milestone is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class TieredProfileMilestone:
    """The record of a tiered profile milestone and its current status."""

    code: str
    title: str
    rate: float
    label: str
    ratio: float
    country: str
    limit: int
    status: TieredProfileMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredProfileMilestoneStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: TieredProfileMilestoneStatus) -> bool:
        match self.status:
            case TieredProfileMilestoneStatus.OPEN:
                return next_ == TieredProfileMilestoneStatus.RESOLVED or next_ == TieredProfileMilestoneStatus.REOPENED
            case TieredProfileMilestoneStatus.IN_REVIEW:
                return next_ == TieredProfileMilestoneStatus.REOPENED
            case TieredProfileMilestoneStatus.RESOLVED:
                return next_ == TieredProfileMilestoneStatus.REOPENED
            case TieredProfileMilestoneStatus.REOPENED:
                return next_ == TieredProfileMilestoneStatus.ARCHIVED
        return False

    def move_to(self, next_: TieredProfileMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered profile milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.title})"

    def net_total(self) -> float:
        return round(self.ratio - float(self.limit), 2)

    def copy(self) -> TieredProfileMilestone:
        return TieredProfileMilestone(
            code=self.code,
            title=self.title,
            rate=self.rate,
            label=self.label,
            ratio=self.ratio,
            country=self.country,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_tiered_profile_milestone(code: str, title: str) -> TieredProfileMilestone:
    """Starts a tiered profile milestone in status open."""
    return TieredProfileMilestone(
        code=code,
        title=title,
        rate=0.0,
        label="",
        ratio=0.0,
        country="",
        limit=0,
        status=TieredProfileMilestoneStatus.OPEN,
    )


class TieredProfileMilestoneRule(Protocol):
    """A rule a tiered profile milestone must pass. Check returns its problems, or none."""

    def check(self, item: TieredProfileMilestone) -> list[str]: ...


@dataclass
class TieredProfileMilestoneRequiredTitleRule:
    message: str

    def check(self, item: TieredProfileMilestone) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredProfileMilestoneRequiredCodeRule:
    message: str

    def check(self, item: TieredProfileMilestone) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredProfileMilestoneCodePrefixRule:
    prefix: str

    def check(self, item: TieredProfileMilestone) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredProfileMilestoneLabelLengthRule:
    max_length: int

    def check(self, item: TieredProfileMilestone) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredProfileMilestoneRequiredCountryRule:
    message: str

    def check(self, item: TieredProfileMilestone) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredProfileMilestoneRateRangeRule:
    min: float
    max: float

    def check(self, item: TieredProfileMilestone) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class TieredProfileMilestoneValidator:
    """Runs every rule of a tiered profile milestone."""

    rules: list[TieredProfileMilestoneRule]

    def validate(self, item: TieredProfileMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredProfileMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredProfileMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_profile_milestone_validator() -> TieredProfileMilestoneValidator:
    return TieredProfileMilestoneValidator(
        rules=[TieredProfileMilestoneRequiredTitleRule(message="tiered profile milestone needs this field"), TieredProfileMilestoneRequiredCodeRule(message="tiered profile milestone needs a value"), TieredProfileMilestoneCodePrefixRule(prefix="REF"), TieredProfileMilestoneLabelLengthRule(max_length=3600), TieredProfileMilestoneRequiredCountryRule(message="tiered profile milestone needs this field"), TieredProfileMilestoneRateRangeRule(min=6.2, max=4781.7)],
    )


class TieredProfileMilestoneStore(Protocol):
    """Keeps tiered profile milestones by code."""

    def find(self, code: str) -> TieredProfileMilestone | None: ...

    def save(self, item: TieredProfileMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredProfileMilestone]: ...


@dataclass
class MemoryTieredProfileMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredProfileMilestone]
    order: list[str]

    def find(self, code: str) -> TieredProfileMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredProfileMilestone) -> None:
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

    def list(self) -> list[TieredProfileMilestone]:
        out: list[TieredProfileMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_profile_milestone_store() -> TieredProfileMilestoneStore:
    return MemoryTieredProfileMilestoneStore(items={}, order=[])


@dataclass
class CachedTieredProfileMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredProfileMilestoneStore
    entries: dict[str, TieredProfileMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredProfileMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredProfileMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredProfileMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredProfileMilestone]:
        return self.inner.list()


def new_cached_tiered_profile_milestone_store(
    inner: MemoryTieredProfileMilestoneStore,
    ttl: int,
    clock: Clock,
) -> TieredProfileMilestoneStore:
    return CachedTieredProfileMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredProfileMilestoneQuery:
    """Selects tiered profile milestones. Empty fields match all."""

    country: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredProfileMilestone) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredProfileMilestone]) -> list[TieredProfileMilestone]:
        matched: list[TieredProfileMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_profile_milestones(
    store: TieredProfileMilestoneStore,
    query: TieredProfileMilestoneQuery,
) -> list[TieredProfileMilestone]:
    return query.apply(store.list())


@dataclass
class TieredProfileMilestoneReport:
    """Totals of tiered profile milestones by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_tiered_profile_milestone_report(
    title: str,
    items: list[TieredProfileMilestone],
    clock: Clock,
) -> TieredProfileMilestoneReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return TieredProfileMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TieredProfileMilestoneDesk:
    """Moves tiered profile milestones through their life cycle and keeps a journal of what it did."""

    store: TieredProfileMilestoneStore
    validator: TieredProfileMilestoneValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered profile milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredProfileMilestoneStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered profile milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredProfileMilestoneStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_tiered_profile_milestone_desk(
    store: TieredProfileMilestoneStore,
    clock: Clock,
) -> TieredProfileMilestoneDesk:
    return TieredProfileMilestoneDesk(
        store=store,
        validator=default_tiered_profile_milestone_validator(),
        clock=clock,
        journal=[],
    )


def tiered_profile_milestone_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def normalize_tiered_profile_milestone_code(code: str) -> str:
    """Puts a tiered profile milestone code in its canonical TPM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TPM-"):
        return clean
    return f"TPM-{clean.replace(' ', '-')}"
