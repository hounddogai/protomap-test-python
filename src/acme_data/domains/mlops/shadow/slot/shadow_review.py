"""Shadow reviews: the record, its validation rules, stores, calculation, views, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ShadowReviewStatus(StrEnum):
    """Where a shadow review is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ShadowReview:
    """The record of a shadow review and its current status."""

    code: str
    label: str
    column: str
    name: str
    expires_at: int
    starts_at: int
    currency: str
    model_id: str
    row_count: int
    status: ShadowReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ShadowReviewStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ShadowReviewStatus) -> bool:
        match self.status:
            case ShadowReviewStatus.DRAFT:
                return next_ == ShadowReviewStatus.CLOSED
            case ShadowReviewStatus.PENDING:
                return next_ == ShadowReviewStatus.CLOSED
            case ShadowReviewStatus.ACTIVE:
                return next_ == ShadowReviewStatus.CLOSED
            case ShadowReviewStatus.SUSPENDED:
                match next_:
                    case ShadowReviewStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ShadowReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"shadow review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def adjusted_total(self) -> float:
        return round(float(self.starts_at) * float(self.expires_at), 2)

    def copy(self) -> ShadowReview:
        return ShadowReview(
            code=self.code,
            label=self.label,
            column=self.column,
            name=self.name,
            expires_at=self.expires_at,
            starts_at=self.starts_at,
            currency=self.currency,
            model_id=self.model_id,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_shadow_review(code: str, label: str) -> ShadowReview:
    """Starts a shadow review in status draft."""
    return ShadowReview(
        code=code,
        label=label,
        column="",
        name="",
        expires_at=0,
        starts_at=0,
        currency="",
        model_id="",
        row_count=0,
        status=ShadowReviewStatus.DRAFT,
    )


class ShadowReviewRule(Protocol):
    """A rule a shadow review must pass. Check returns its problems, or none."""

    def check(self, item: ShadowReview) -> list[str]: ...


@dataclass
class ShadowReviewLabelLengthRule:
    max_length: int

    def check(self, item: ShadowReview) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ShadowReviewRequiredNameRule:
    message: str

    def check(self, item: ShadowReview) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ShadowReviewRowCountRangeRule:
    min: int
    max: int

    def check(self, item: ShadowReview) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class ShadowReviewValidator:
    """Runs every rule of a shadow review."""

    rules: list[ShadowReviewRule]

    def validate(self, item: ShadowReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ShadowReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ShadowReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_shadow_review_validator() -> ShadowReviewValidator:
    return ShadowReviewValidator(
        rules=[ShadowReviewLabelLengthRule(max_length=1000), ShadowReviewRequiredNameRule(message="shadow review needs an entry"), ShadowReviewRowCountRangeRule(min=80, max=86400)],
    )


class ShadowReviewStore(Protocol):
    """Keeps shadow reviews by code."""

    def find(self, code: str) -> ShadowReview | None: ...

    def save(self, item: ShadowReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ShadowReview]: ...


@dataclass
class MemoryShadowReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ShadowReview]
    order: list[str]

    def find(self, code: str) -> ShadowReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ShadowReview) -> None:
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

    def list(self) -> list[ShadowReview]:
        out: list[ShadowReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_shadow_review_store() -> ShadowReviewStore:
    return MemoryShadowReviewStore(items={}, order=[])


@dataclass
class CachedShadowReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryShadowReviewStore
    entries: dict[str, ShadowReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ShadowReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ShadowReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ShadowReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ShadowReview]:
        return self.inner.list()


def new_cached_shadow_review_store(inner: MemoryShadowReviewStore, ttl: int, clock: Clock) -> ShadowReviewStore:
    return CachedShadowReviewStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ShadowReviewQuery:
    """Selects shadow reviews. Empty fields match all."""

    label: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ShadowReview) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ShadowReview]) -> list[ShadowReview]:
        matched: list[ShadowReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_shadow_reviews(store: ShadowReviewStore, query: ShadowReviewQuery) -> list[ShadowReview]:
    return query.apply(store.list())


class ShadowReviewFactor(Protocol):
    """One step of the shadow review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ShadowReview, value: float) -> float: ...


@dataclass
class CapShadowReviewAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ShadowReview, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ShadowReviewRowCountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus row count times {self.weight}"

    def adjust(self, item: ShadowReview, value: float) -> float:
        return value + float(item.row_count) * self.weight


@dataclass
class MinimumShadowReviewAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ShadowReview, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ShadowReviewEngine:
    """Runs the shadow review steps in order and keeps a trace of each."""

    steps: list[ShadowReviewFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ShadowReview) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[ShadowReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_shadow_review_engine() -> ShadowReviewEngine:
    return ShadowReviewEngine(
        steps=[CapShadowReviewAdjuster(cap=28390.0), ShadowReviewRowCountOffsetAdjuster(weight=0.23), MinimumShadowReviewAdjuster(minimum=8.9)],
        trace=[],
        floor=3.8,
        ceiling=74188.1,
    )


@dataclass
class ShadowReviewView:
    """How screens and exports show a shadow review."""

    code: str
    label_text: str
    column_text: str
    name: str
    expires_at_text: str
    starts_at_text: str
    currency_text: str
    model_id_text: str
    row_count: str
    status_label: str


def to_shadow_review_view(item: ShadowReview) -> ShadowReviewView:
    return ShadowReviewView(
        code=truncate(item.code, 40),
        label_text=item.label,
        column_text=item.column,
        name=item.name,
        expires_at_text=str(item.expires_at),
        starts_at_text=str(item.starts_at),
        currency_text=item.currency,
        model_id_text=item.model_id,
        row_count=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_shadow_review_views(items: list[ShadowReview]) -> list[ShadowReviewView]:
    views: list[ShadowReviewView] = []
    for item in items:
        views.append(to_shadow_review_view(item))
    return views


def sum_shadow_review_view(view: ShadowReviewView) -> float:
    parsed_expires_at = int(view.expires_at_text)
    parsed_starts_at = int(view.starts_at_text)
    parsed_row_count = int(view.row_count)
    return float(parsed_expires_at) + float(parsed_starts_at) + float(parsed_row_count)


@dataclass
class ShadowReviewReport:
    """Totals of shadow reviews by label."""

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


def build_shadow_review_report(title: str, items: list[ShadowReview], clock: Clock) -> ShadowReviewReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return ShadowReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ShadowReviewManager:
    """Moves shadow reviews through their life cycle and keeps a journal of what it did."""

    store: ShadowReviewStore
    validator: ShadowReviewValidator
    clock: Clock
    journal: list[str]
    engine: ShadowReviewEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow review {code} not found")
        self.validator.require_valid(item)
        item.move_to(ShadowReviewStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ShadowReviewStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow review {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_shadow_review_manager(store: ShadowReviewStore, clock: Clock) -> ShadowReviewManager:
    return ShadowReviewManager(
        store=store,
        validator=default_shadow_review_validator(),
        clock=clock,
        journal=[],
        engine=default_shadow_review_engine(),
    )


def shadow_review_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.62
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_shadow_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("shadow-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_shadow_review_code(code: str) -> str:
    """Puts a shadow review code in its canonical SR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SR-"):
        return clean
    return f"SR-{clean.replace(' ', '-')}"


def shadow_review_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600
