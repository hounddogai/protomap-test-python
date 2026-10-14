"""Default classification adjustments: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultClassificationAdjustmentStatus(StrEnum):
    """Where a default classification adjustment is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DefaultClassificationAdjustment:
    """One default classification adjustment, with what the planners need to act on it."""

    code: str
    title: str
    window_days: int
    checksum: str
    tags: list[str]
    amount: float
    floor_value: float
    rate: float
    accuracy: float
    status: DefaultClassificationAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultClassificationAdjustmentStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultClassificationAdjustmentStatus) -> bool:
        match self.status:
            case DefaultClassificationAdjustmentStatus.REQUESTED:
                match next_:
                    case DefaultClassificationAdjustmentStatus.REVOKED:
                        return True
                return False
            case DefaultClassificationAdjustmentStatus.GRANTED:
                match next_:
                    case DefaultClassificationAdjustmentStatus.REVOKED | DefaultClassificationAdjustmentStatus.EXPIRED:
                        return True
                return False
            case DefaultClassificationAdjustmentStatus.REVOKED:
                return next_ == DefaultClassificationAdjustmentStatus.EXPIRED
        return False

    def move_to(self, next_: DefaultClassificationAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default classification adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_total(self) -> float:
        return round(self.rate + self.floor_value, 2)

    def copy(self) -> DefaultClassificationAdjustment:
        return DefaultClassificationAdjustment(
            code=self.code,
            title=self.title,
            window_days=self.window_days,
            checksum=self.checksum,
            tags=self.tags,
            amount=self.amount,
            floor_value=self.floor_value,
            rate=self.rate,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_default_classification_adjustment(code: str, title: str) -> DefaultClassificationAdjustment:
    """Starts a default classification adjustment in status requested."""
    return DefaultClassificationAdjustment(
        code=code,
        title=title,
        window_days=0,
        checksum="",
        tags=[],
        amount=0.0,
        floor_value=0.0,
        rate=0.0,
        accuracy=0.0,
        status=DefaultClassificationAdjustmentStatus.REQUESTED,
    )


class DefaultClassificationAdjustmentRule(Protocol):
    """A rule a default classification adjustment must pass. Check returns its problems, or none."""

    def check(self, item: DefaultClassificationAdjustment) -> list[str]: ...


@dataclass
class DefaultClassificationAdjustmentTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: DefaultClassificationAdjustment) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class DefaultClassificationAdjustmentAmountRangeRule:
    min: float
    max: float

    def check(self, item: DefaultClassificationAdjustment) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class DefaultClassificationAdjustmentFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: DefaultClassificationAdjustment) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultClassificationAdjustmentValidator:
    """Runs every rule of a default classification adjustment."""

    rules: list[DefaultClassificationAdjustmentRule]

    def validate(self, item: DefaultClassificationAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultClassificationAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultClassificationAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_classification_adjustment_validator() -> DefaultClassificationAdjustmentValidator:
    return DefaultClassificationAdjustmentValidator(
        rules=[DefaultClassificationAdjustmentTagsLimitRule(max_count=64, banned=["scheduled"]), DefaultClassificationAdjustmentAmountRangeRule(min=0.8, max=4565.5), DefaultClassificationAdjustmentFloorValueRangeRule(min=6.0, max=1770.5)],
    )


class DefaultClassificationAdjustmentStore(Protocol):
    """Keeps default classification adjustments by code."""

    def find(self, code: str) -> DefaultClassificationAdjustment | None: ...

    def save(self, item: DefaultClassificationAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultClassificationAdjustment]: ...


@dataclass
class MemoryDefaultClassificationAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultClassificationAdjustment]
    order: list[str]

    def find(self, code: str) -> DefaultClassificationAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultClassificationAdjustment) -> None:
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

    def list(self) -> list[DefaultClassificationAdjustment]:
        out: list[DefaultClassificationAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_classification_adjustment_store() -> DefaultClassificationAdjustmentStore:
    return MemoryDefaultClassificationAdjustmentStore(items={}, order=[])


@dataclass
class CachedDefaultClassificationAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultClassificationAdjustmentStore
    entries: dict[str, DefaultClassificationAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultClassificationAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultClassificationAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultClassificationAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultClassificationAdjustment]:
        return self.inner.list()


def new_cached_default_classification_adjustment_store(
    inner: MemoryDefaultClassificationAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> DefaultClassificationAdjustmentStore:
    return CachedDefaultClassificationAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultClassificationAdjustmentQuery:
    """Selects default classification adjustments. Empty fields match all."""

    title: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultClassificationAdjustment) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultClassificationAdjustment]) -> list[DefaultClassificationAdjustment]:
        matched: list[DefaultClassificationAdjustment] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_classification_adjustments(
    store: DefaultClassificationAdjustmentStore,
    query: DefaultClassificationAdjustmentQuery,
) -> list[DefaultClassificationAdjustment]:
    return query.apply(store.list())


@dataclass
class DefaultClassificationAdjustmentReport:
    """Totals of default classification adjustments by title."""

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


def build_default_classification_adjustment_report(
    title: str,
    items: list[DefaultClassificationAdjustment],
    clock: Clock,
) -> DefaultClassificationAdjustmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return DefaultClassificationAdjustmentReport(
        title=title,
        totals=totals,
        counts=counts,
        generated_at=clock.now(),
    )


@dataclass
class DefaultClassificationAdjustmentDesk:
    """Moves default classification adjustments through their life cycle and keeps a journal of what it did."""

    store: DefaultClassificationAdjustmentStore
    validator: DefaultClassificationAdjustmentValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default classification adjustment {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultClassificationAdjustmentStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default classification adjustment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultClassificationAdjustmentStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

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


def new_default_classification_adjustment_desk(
    store: DefaultClassificationAdjustmentStore,
    clock: Clock,
) -> DefaultClassificationAdjustmentDesk:
    return DefaultClassificationAdjustmentDesk(
        store=store,
        validator=default_default_classification_adjustment_validator(),
        clock=clock,
        journal=[],
    )


def default_classification_adjustment_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def merge_default_classification_adjustment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_default_classification_adjustment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-classification-adjustment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
