"""Snapshot reviews: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SnapshotReviewStatus(StrEnum):
    """Where a snapshot review is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class SnapshotReview:
    """A snapshot review as the snapshot team keeps it."""

    code: str
    name: str
    rate: float
    version: int
    category: str
    schema_version: int
    bytes_scanned: int
    retries: int
    grace_days: int
    ceiling: float
    locale: str
    status: SnapshotReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SnapshotReviewStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: SnapshotReviewStatus) -> bool:
        match self.status:
            case SnapshotReviewStatus.REQUESTED:
                return next_ == SnapshotReviewStatus.REVOKED or next_ == SnapshotReviewStatus.EXPIRED
            case SnapshotReviewStatus.GRANTED:
                match next_:
                    case SnapshotReviewStatus.REVOKED | SnapshotReviewStatus.EXPIRED:
                        return True
                return False
            case SnapshotReviewStatus.REVOKED:
                return next_ == SnapshotReviewStatus.EXPIRED
        return False

    def move_to(self, next_: SnapshotReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"snapshot review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'snapshot review'} {self.code}"

    def projected_total(self) -> float:
        return round(self.ceiling + float(self.schema_version), 2)

    def copy(self) -> SnapshotReview:
        return SnapshotReview(
            code=self.code,
            name=self.name,
            rate=self.rate,
            version=self.version,
            category=self.category,
            schema_version=self.schema_version,
            bytes_scanned=self.bytes_scanned,
            retries=self.retries,
            grace_days=self.grace_days,
            ceiling=self.ceiling,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_snapshot_review(code: str, name: str) -> SnapshotReview:
    """Starts a snapshot review in status requested."""
    return SnapshotReview(
        code=code,
        name=name,
        rate=0.0,
        version=0,
        category="",
        schema_version=0,
        bytes_scanned=0,
        retries=0,
        grace_days=0,
        ceiling=0.0,
        locale="",
        status=SnapshotReviewStatus.REQUESTED,
    )


class SnapshotReviewRule(Protocol):
    """A rule a snapshot review must pass. Check returns its problems, or none."""

    def check(self, item: SnapshotReview) -> list[str]: ...


@dataclass
class SnapshotReviewRequiredNameRule:
    message: str

    def check(self, item: SnapshotReview) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class SnapshotReviewVersionRangeRule:
    min: int
    max: int

    def check(self, item: SnapshotReview) -> list[str]:
        value = item.version
        if value < self.min or value > self.max:
            return [f"version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SnapshotReviewCodeLengthRule:
    max_length: int

    def check(self, item: SnapshotReview) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SnapshotReviewValidator:
    """Runs every rule of a snapshot review."""

    rules: list[SnapshotReviewRule]

    def validate(self, item: SnapshotReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SnapshotReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SnapshotReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_snapshot_review_validator() -> SnapshotReviewValidator:
    return SnapshotReviewValidator(
        rules=[SnapshotReviewRequiredNameRule(message="snapshot review needs an entry"), SnapshotReviewVersionRangeRule(min=16, max=255), SnapshotReviewCodeLengthRule(max_length=16)],
    )


class SnapshotReviewStore(Protocol):
    """Keeps snapshot reviews by code."""

    def find(self, code: str) -> SnapshotReview | None: ...

    def save(self, item: SnapshotReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SnapshotReview]: ...


@dataclass
class MemorySnapshotReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SnapshotReview]
    order: list[str]

    def find(self, code: str) -> SnapshotReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SnapshotReview) -> None:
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

    def list(self) -> list[SnapshotReview]:
        out: list[SnapshotReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_snapshot_review_store() -> SnapshotReviewStore:
    return MemorySnapshotReviewStore(items={}, order=[])


@dataclass
class CachedSnapshotReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySnapshotReviewStore
    entries: dict[str, SnapshotReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SnapshotReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SnapshotReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SnapshotReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SnapshotReview]:
        return self.inner.list()


def new_cached_snapshot_review_store(
    inner: MemorySnapshotReviewStore,
    ttl: int,
    clock: Clock,
) -> SnapshotReviewStore:
    return CachedSnapshotReviewStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SnapshotReviewQuery:
    """Selects snapshot reviews. Empty fields match all."""

    category: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: SnapshotReview) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SnapshotReview]) -> list[SnapshotReview]:
        matched: list[SnapshotReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_snapshot_reviews(store: SnapshotReviewStore, query: SnapshotReviewQuery) -> list[SnapshotReview]:
    return query.apply(store.list())


class SnapshotReviewStep(Protocol):
    """One step of the snapshot review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SnapshotReview, value: float) -> float: ...


@dataclass
class RoundingSnapshotReviewAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SnapshotReview, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedSnapshotReviewAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SnapshotReview, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SnapshotReviewGraceDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus grace days times {self.weight}"

    def adjust(self, item: SnapshotReview, value: float) -> float:
        return value + float(item.grace_days) * self.weight


@dataclass
class CategorySnapshotReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: SnapshotReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapSnapshotReviewAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SnapshotReview, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SnapshotReviewEngine:
    """Runs the snapshot review steps in order and keeps a trace of each."""

    steps: list[SnapshotReviewStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SnapshotReview) -> float:
        current = item.projected_total()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SnapshotReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_snapshot_review_engine(flags: Registry) -> SnapshotReviewEngine:
    return SnapshotReviewEngine(
        steps=[RoundingSnapshotReviewAdjuster(step=5.0), FlaggedSnapshotReviewAdjuster(flags=flags, flag="snapshot-review-scheduled", percent=-7.4), SnapshotReviewGraceDaysOffsetAdjuster(weight=1.24), CategorySnapshotReviewAdjuster(factors={"east": 1.17, "central": 1.37}), CapSnapshotReviewAdjuster(cap=36082.0)],
        trace=[],
        floor=3.4,
        ceiling=33886.1,
    )


@dataclass
class SnapshotReviewView:
    """How screens and exports show a snapshot review."""

    code: str
    name: str
    rate_text: str
    version: str
    category: str
    schema_version: str
    bytes_scanned: str
    retries: str
    grace_days_text: str
    ceiling: str
    locale: str
    status_label: str


def to_snapshot_review_view(item: SnapshotReview) -> SnapshotReviewView:
    return SnapshotReviewView(
        code=item.code,
        name=truncate(item.name, 64),
        rate_text=format(item.rate, ".2f"),
        version=str(item.version),
        category=item.category,
        schema_version=str(item.schema_version),
        bytes_scanned=str(item.bytes_scanned),
        retries=str(item.retries),
        grace_days_text=str(item.grace_days),
        ceiling=format(item.ceiling, ".2f"),
        locale=item.locale,
        status_label=f"{item.status}".upper(),
    )


def to_snapshot_review_views(items: list[SnapshotReview]) -> list[SnapshotReviewView]:
    views: list[SnapshotReviewView] = []
    for item in items:
        views.append(to_snapshot_review_view(item))
    return views


def sum_snapshot_review_view(view: SnapshotReviewView) -> float:
    parsed_rate = float(view.rate_text)
    parsed_version = int(view.version)
    parsed_schema_version = int(view.schema_version)
    return parsed_rate + float(parsed_version) + float(parsed_schema_version)


@dataclass
class SnapshotReviewReport:
    """Totals of snapshot reviews by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_snapshot_review_report(title: str, items: list[SnapshotReview], clock: Clock) -> SnapshotReviewReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return SnapshotReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SnapshotReviewDesk:
    """Moves snapshot reviews through their life cycle and keeps a journal of what it did."""

    store: SnapshotReviewStore
    validator: SnapshotReviewValidator
    clock: Clock
    journal: list[str]
    engine: SnapshotReviewEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"snapshot review {code} not found")
        self.validator.require_valid(item)
        item.move_to(SnapshotReviewStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"snapshot review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SnapshotReviewStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"snapshot review {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_snapshot_review_desk(store: SnapshotReviewStore, clock: Clock, flags: Registry) -> SnapshotReviewDesk:
    return SnapshotReviewDesk(
        store=store,
        validator=default_snapshot_review_validator(),
        clock=clock,
        journal=[],
        engine=default_snapshot_review_engine(flags),
    )


def probe_snapshot_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("snapshot-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def snapshot_review_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 54816.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 54816.0:
            break
        spent += amount
        accepted += 1
    return accepted
