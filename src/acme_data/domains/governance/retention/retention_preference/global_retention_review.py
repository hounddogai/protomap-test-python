"""Global retention reviews: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalRetentionReviewStatus(StrEnum):
    """Where a global retention review is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class GlobalRetentionReview:
    """One global retention review, with what the planners need to act on it."""

    code: str
    label: str
    column: str
    sample_rate: float
    score: float
    duration_minutes: int
    visible: bool
    phone: str
    timezone: str
    status: GlobalRetentionReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalRetentionReviewStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: GlobalRetentionReviewStatus) -> bool:
        match self.status:
            case GlobalRetentionReviewStatus.IDLE:
                match next_:
                    case GlobalRetentionReviewStatus.WARMING | GlobalRetentionReviewStatus.STOPPED:
                        return True
                return False
            case GlobalRetentionReviewStatus.WARMING:
                match next_:
                    case GlobalRetentionReviewStatus.READY | GlobalRetentionReviewStatus.STOPPED:
                        return True
                return False
            case GlobalRetentionReviewStatus.READY:
                match next_:
                    case GlobalRetentionReviewStatus.DRAINING:
                        return True
                return False
            case GlobalRetentionReviewStatus.DRAINING:
                return next_ == GlobalRetentionReviewStatus.STOPPED
        return False

    def move_to(self, next_: GlobalRetentionReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global retention review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'global retention review'} {self.code}"

    def effective_total(self) -> float:
        return round(self.sample_rate * self.score, 2)

    def copy(self) -> GlobalRetentionReview:
        return GlobalRetentionReview(
            code=self.code,
            label=self.label,
            column=self.column,
            sample_rate=self.sample_rate,
            score=self.score,
            duration_minutes=self.duration_minutes,
            visible=self.visible,
            phone=self.phone,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_global_retention_review(code: str, label: str) -> GlobalRetentionReview:
    """Starts a global retention review in status idle."""
    return GlobalRetentionReview(
        code=code,
        label=label,
        column="",
        sample_rate=0.0,
        score=0.0,
        duration_minutes=0,
        visible=False,
        phone="",
        timezone="",
        status=GlobalRetentionReviewStatus.IDLE,
    )


class GlobalRetentionReviewRule(Protocol):
    """A rule a global retention review must pass. Check returns its problems, or none."""

    def check(self, item: GlobalRetentionReview) -> list[str]: ...


@dataclass
class GlobalRetentionReviewCodeLengthRule:
    max_length: int

    def check(self, item: GlobalRetentionReview) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalRetentionReviewRequiredPhoneRule:
    message: str

    def check(self, item: GlobalRetentionReview) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalRetentionReviewLabelLengthRule:
    max_length: int

    def check(self, item: GlobalRetentionReview) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalRetentionReviewDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: GlobalRetentionReview) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class GlobalRetentionReviewPhoneLengthRule:
    max_length: int

    def check(self, item: GlobalRetentionReview) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalRetentionReviewValidator:
    """Runs every rule of a global retention review."""

    rules: list[GlobalRetentionReviewRule]

    def validate(self, item: GlobalRetentionReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalRetentionReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalRetentionReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_retention_review_validator() -> GlobalRetentionReviewValidator:
    return GlobalRetentionReviewValidator(
        rules=[GlobalRetentionReviewCodeLengthRule(max_length=3600), GlobalRetentionReviewRequiredPhoneRule(message="global retention review needs this field"), GlobalRetentionReviewLabelLengthRule(max_length=80), GlobalRetentionReviewDurationMinutesRangeRule(min=80, max=3600), GlobalRetentionReviewPhoneLengthRule(max_length=16)],
    )


class GlobalRetentionReviewStore(Protocol):
    """Keeps global retention reviews by code."""

    def find(self, code: str) -> GlobalRetentionReview | None: ...

    def save(self, item: GlobalRetentionReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalRetentionReview]: ...


@dataclass
class MemoryGlobalRetentionReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalRetentionReview]
    order: list[str]

    def find(self, code: str) -> GlobalRetentionReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalRetentionReview) -> None:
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

    def list(self) -> list[GlobalRetentionReview]:
        out: list[GlobalRetentionReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_retention_review_store() -> GlobalRetentionReviewStore:
    return MemoryGlobalRetentionReviewStore(items={}, order=[])


@dataclass
class CachedGlobalRetentionReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalRetentionReviewStore
    entries: dict[str, GlobalRetentionReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalRetentionReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalRetentionReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalRetentionReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalRetentionReview]:
        return self.inner.list()


def new_cached_global_retention_review_store(
    inner: MemoryGlobalRetentionReviewStore,
    ttl: int,
    clock: Clock,
) -> GlobalRetentionReviewStore:
    return CachedGlobalRetentionReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalRetentionReviewQuery:
    """Selects global retention reviews. Empty fields match all."""

    label: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalRetentionReview) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalRetentionReview]) -> list[GlobalRetentionReview]:
        matched: list[GlobalRetentionReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_retention_reviews(
    store: GlobalRetentionReviewStore,
    query: GlobalRetentionReviewQuery,
) -> list[GlobalRetentionReview]:
    return query.apply(store.list())


@dataclass
class GlobalRetentionReviewReport:
    """Totals of global retention reviews by label."""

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


def build_global_retention_review_report(
    title: str,
    items: list[GlobalRetentionReview],
    clock: Clock,
) -> GlobalRetentionReviewReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return GlobalRetentionReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlobalRetentionReviewCoordinator:
    """Moves global retention reviews through their life cycle and keeps a journal of what it did."""

    store: GlobalRetentionReviewStore
    validator: GlobalRetentionReviewValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global retention review {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalRetentionReviewStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global retention review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalRetentionReviewStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_global_retention_review_coordinator(
    store: GlobalRetentionReviewStore,
    clock: Clock,
) -> GlobalRetentionReviewCoordinator:
    return GlobalRetentionReviewCoordinator(
        store=store,
        validator=default_global_retention_review_validator(),
        clock=clock,
        journal=[],
    )


def global_retention_review_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.41
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def global_retention_review_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 92227.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 92227.0:
            break
        spent += amount
        accepted += 1
    return accepted
