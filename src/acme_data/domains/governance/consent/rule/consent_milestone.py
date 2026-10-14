"""Consent milestones: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ConsentMilestoneStatus(StrEnum):
    """Where a consent milestone is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ConsentMilestone:
    """A consent milestone as the consent team keeps it."""

    code: str
    title: str
    checksum: str
    sample_rate: float
    weight: float
    priority: int
    attempts: int
    score: float
    locale: str
    external_ref: str
    status: ConsentMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsentMilestoneStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ConsentMilestoneStatus) -> bool:
        match self.status:
            case ConsentMilestoneStatus.PLANNED:
                return next_ == ConsentMilestoneStatus.IN_PROGRESS
            case ConsentMilestoneStatus.SCHEDULED:
                match next_:
                    case ConsentMilestoneStatus.COMPLETED | ConsentMilestoneStatus.CANCELLED:
                        return True
                return False
            case ConsentMilestoneStatus.IN_PROGRESS:
                match next_:
                    case ConsentMilestoneStatus.COMPLETED:
                        return True
                return False
            case ConsentMilestoneStatus.COMPLETED:
                match next_:
                    case ConsentMilestoneStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ConsentMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consent milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def projected_exposure(self) -> float:
        return round(self.sample_rate - self.score, 2)

    def copy(self) -> ConsentMilestone:
        return ConsentMilestone(
            code=self.code,
            title=self.title,
            checksum=self.checksum,
            sample_rate=self.sample_rate,
            weight=self.weight,
            priority=self.priority,
            attempts=self.attempts,
            score=self.score,
            locale=self.locale,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_consent_milestone(code: str, title: str) -> ConsentMilestone:
    """Starts a consent milestone in status planned."""
    return ConsentMilestone(
        code=code,
        title=title,
        checksum="",
        sample_rate=0.0,
        weight=0.0,
        priority=0,
        attempts=0,
        score=0.0,
        locale="",
        external_ref="",
        status=ConsentMilestoneStatus.PLANNED,
    )


class ConsentMilestoneRule(Protocol):
    """A rule a consent milestone must pass. Check returns its problems, or none."""

    def check(self, item: ConsentMilestone) -> list[str]: ...


@dataclass
class ConsentMilestoneCodeLengthRule:
    max_length: int

    def check(self, item: ConsentMilestone) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsentMilestoneRequiredCodeRule:
    message: str

    def check(self, item: ConsentMilestone) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsentMilestoneRequiredTitleRule:
    message: str

    def check(self, item: ConsentMilestone) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsentMilestoneChecksumLengthRule:
    max_length: int

    def check(self, item: ConsentMilestone) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsentMilestoneLocaleLengthRule:
    max_length: int

    def check(self, item: ConsentMilestone) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsentMilestoneRequiredChecksumRule:
    message: str

    def check(self, item: ConsentMilestone) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsentMilestoneValidator:
    """Runs every rule of a consent milestone."""

    rules: list[ConsentMilestoneRule]

    def validate(self, item: ConsentMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConsentMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsentMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consent_milestone_validator() -> ConsentMilestoneValidator:
    return ConsentMilestoneValidator(
        rules=[ConsentMilestoneCodeLengthRule(max_length=80), ConsentMilestoneRequiredCodeRule(message="consent milestone needs this field"), ConsentMilestoneRequiredTitleRule(message="consent milestone needs a value"), ConsentMilestoneChecksumLengthRule(max_length=255), ConsentMilestoneLocaleLengthRule(max_length=1000), ConsentMilestoneRequiredChecksumRule(message="consent milestone needs an entry")],
    )


class ConsentMilestoneStore(Protocol):
    """Keeps consent milestones by code."""

    def find(self, code: str) -> ConsentMilestone | None: ...

    def save(self, item: ConsentMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsentMilestone]: ...


@dataclass
class MemoryConsentMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsentMilestone]
    order: list[str]

    def find(self, code: str) -> ConsentMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsentMilestone) -> None:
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

    def list(self) -> list[ConsentMilestone]:
        out: list[ConsentMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consent_milestone_store() -> ConsentMilestoneStore:
    return MemoryConsentMilestoneStore(items={}, order=[])


@dataclass
class CachedConsentMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsentMilestoneStore
    entries: dict[str, ConsentMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsentMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsentMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsentMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsentMilestone]:
        return self.inner.list()


def new_cached_consent_milestone_store(
    inner: MemoryConsentMilestoneStore,
    ttl: int,
    clock: Clock,
) -> ConsentMilestoneStore:
    return CachedConsentMilestoneStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConsentMilestoneQuery:
    """Selects consent milestones. Empty fields match all."""

    locale: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConsentMilestone) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsentMilestone]) -> list[ConsentMilestone]:
        matched: list[ConsentMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consent_milestones(store: ConsentMilestoneStore, query: ConsentMilestoneQuery) -> list[ConsentMilestone]:
    return query.apply(store.list())


@dataclass
class ConsentMilestoneView:
    """How screens and exports show a consent milestone."""

    code: str
    title: str
    checksum_text: str
    sample_rate: str
    weight: str
    priority_text: str
    attempts: str
    score: str
    locale: str
    external_ref: str
    status_label: str


def to_consent_milestone_view(item: ConsentMilestone) -> ConsentMilestoneView:
    return ConsentMilestoneView(
        code=item.code,
        title=item.title,
        checksum_text=truncate(item.checksum, 120),
        sample_rate=format(item.sample_rate, ".2f"),
        weight=format(item.weight, ".2f"),
        priority_text=str(item.priority),
        attempts=str(item.attempts),
        score=format(item.score, ".2f"),
        locale=truncate(item.locale, 64),
        external_ref=item.external_ref,
        status_label=f"{item.status}".upper(),
    )


def to_consent_milestone_views(items: list[ConsentMilestone]) -> list[ConsentMilestoneView]:
    views: list[ConsentMilestoneView] = []
    for item in items:
        views.append(to_consent_milestone_view(item))
    return views


def sum_consent_milestone_view(view: ConsentMilestoneView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    parsed_weight = float(view.weight)
    parsed_priority = int(view.priority_text)
    return parsed_sample_rate + parsed_weight + float(parsed_priority)


@dataclass
class ConsentMilestoneReport:
    """Totals of consent milestones by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_consent_milestone_report(
    title: str,
    items: list[ConsentMilestone],
    clock: Clock,
) -> ConsentMilestoneReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_exposure()
        counts[key] = counts.get(key, 0) + 1
    return ConsentMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def consent_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 12476.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 12476.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_consent_milestone_code(code: str) -> str:
    """Puts a consent milestone code in its canonical CM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CM-"):
        return clean
    return f"CM-{clean.replace(' ', '-')}"


def consent_milestone_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
