"""Training run preferences: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.evaluation.review.evaluation_review import EvaluationReview
from acme_data.domains.mlops.evaluation.review.pending_evaluation_segment import pending_evaluation_segment_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TrainingRunPreferenceStatus(StrEnum):
    """Where a training run preference is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class TrainingRunPreference:
    """A training run preference as the training run team keeps it."""

    code: str
    title: str
    null_ratio: float
    margin: float
    job_id: str
    category: str
    discount: float
    status: TrainingRunPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TrainingRunPreferenceStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: TrainingRunPreferenceStatus) -> bool:
        match self.status:
            case TrainingRunPreferenceStatus.DRAFT:
                match next_:
                    case TrainingRunPreferenceStatus.PENDING | TrainingRunPreferenceStatus.SUSPENDED:
                        return True
                return False
            case TrainingRunPreferenceStatus.PENDING:
                return next_ == TrainingRunPreferenceStatus.ACTIVE or next_ == TrainingRunPreferenceStatus.SUSPENDED
            case TrainingRunPreferenceStatus.ACTIVE:
                match next_:
                    case TrainingRunPreferenceStatus.SUSPENDED:
                        return True
                return False
            case TrainingRunPreferenceStatus.SUSPENDED:
                return next_ == TrainingRunPreferenceStatus.CLOSED
        return False

    def move_to(self, next_: TrainingRunPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"training run preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'training run preference'} {self.code}"

    def effective_total(self) -> float:
        return round(self.null_ratio + self.margin, 2)

    def copy(self) -> TrainingRunPreference:
        return TrainingRunPreference(
            code=self.code,
            title=self.title,
            null_ratio=self.null_ratio,
            margin=self.margin,
            job_id=self.job_id,
            category=self.category,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_training_run_preference(code: str, title: str) -> TrainingRunPreference:
    """Starts a training run preference in status draft."""
    return TrainingRunPreference(
        code=code,
        title=title,
        null_ratio=0.0,
        margin=0.0,
        job_id="",
        category="",
        discount=0.0,
        status=TrainingRunPreferenceStatus.DRAFT,
    )


class TrainingRunPreferenceRule(Protocol):
    """A rule a training run preference must pass. Check returns its problems, or none."""

    def check(self, item: TrainingRunPreference) -> list[str]: ...


@dataclass
class TrainingRunPreferenceDiscountRangeRule:
    min: float
    max: float

    def check(self, item: TrainingRunPreference) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class TrainingRunPreferenceMarginRangeRule:
    min: float
    max: float

    def check(self, item: TrainingRunPreference) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TrainingRunPreferenceJobIdLengthRule:
    max_length: int

    def check(self, item: TrainingRunPreference) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TrainingRunPreferenceRequiredCategoryRule:
    message: str

    def check(self, item: TrainingRunPreference) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class TrainingRunPreferenceCodeLengthRule:
    max_length: int

    def check(self, item: TrainingRunPreference) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TrainingRunPreferenceValidator:
    """Runs every rule of a training run preference."""

    rules: list[TrainingRunPreferenceRule]

    def validate(self, item: TrainingRunPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TrainingRunPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TrainingRunPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_training_run_preference_validator() -> TrainingRunPreferenceValidator:
    return TrainingRunPreferenceValidator(
        rules=[TrainingRunPreferenceDiscountRangeRule(min=8.1, max=2020.2), TrainingRunPreferenceMarginRangeRule(min=9.9, max=2144.8), TrainingRunPreferenceJobIdLengthRule(max_length=16), TrainingRunPreferenceRequiredCategoryRule(message="training run preference needs this field"), TrainingRunPreferenceCodeLengthRule(max_length=16)],
    )


class TrainingRunPreferenceStore(Protocol):
    """Keeps training run preferences by code."""

    def find(self, code: str) -> TrainingRunPreference | None: ...

    def save(self, item: TrainingRunPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TrainingRunPreference]: ...


@dataclass
class MemoryTrainingRunPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TrainingRunPreference]
    order: list[str]

    def find(self, code: str) -> TrainingRunPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TrainingRunPreference) -> None:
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

    def list(self) -> list[TrainingRunPreference]:
        out: list[TrainingRunPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_training_run_preference_store() -> TrainingRunPreferenceStore:
    return MemoryTrainingRunPreferenceStore(items={}, order=[])


@dataclass
class CachedTrainingRunPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTrainingRunPreferenceStore
    entries: dict[str, TrainingRunPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TrainingRunPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TrainingRunPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TrainingRunPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TrainingRunPreference]:
        return self.inner.list()


def new_cached_training_run_preference_store(
    inner: MemoryTrainingRunPreferenceStore,
    ttl: int,
    clock: Clock,
) -> TrainingRunPreferenceStore:
    return CachedTrainingRunPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TrainingRunPreferenceQuery:
    """Selects training run preferences. Empty fields match all."""

    category: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: TrainingRunPreference) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TrainingRunPreference]) -> list[TrainingRunPreference]:
        matched: list[TrainingRunPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_training_run_preferences(
    store: TrainingRunPreferenceStore,
    query: TrainingRunPreferenceQuery,
) -> list[TrainingRunPreference]:
    return query.apply(store.list())


@dataclass
class TrainingRunPreferenceView:
    """How screens and exports show a training run preference."""

    code: str
    title: str
    null_ratio: str
    margin: str
    job_id: str
    category_text: str
    discount: str
    status_label: str


def to_training_run_preference_view(item: TrainingRunPreference) -> TrainingRunPreferenceView:
    return TrainingRunPreferenceView(
        code=truncate(item.code, 80),
        title=item.title,
        null_ratio=format(item.null_ratio, ".2f"),
        margin=format(item.margin, ".2f"),
        job_id=item.job_id,
        category_text=item.category,
        discount=format(item.discount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_training_run_preference_views(items: list[TrainingRunPreference]) -> list[TrainingRunPreferenceView]:
    views: list[TrainingRunPreferenceView] = []
    for item in items:
        views.append(to_training_run_preference_view(item))
    return views


def sum_training_run_preference_view(view: TrainingRunPreferenceView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_margin = float(view.margin)
    parsed_discount = float(view.discount)
    return parsed_null_ratio + parsed_margin + parsed_discount


@dataclass
class TrainingRunPreferenceReport:
    """Totals of training run preferences by category."""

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


def build_training_run_preference_report(
    title: str,
    items: list[TrainingRunPreference],
    clock: Clock,
) -> TrainingRunPreferenceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return TrainingRunPreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TrainingRunPreferenceDesk:
    """Moves training run preferences through their life cycle and keeps a journal of what it did."""

    store: TrainingRunPreferenceStore
    validator: TrainingRunPreferenceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"training run preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(TrainingRunPreferenceStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"training run preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TrainingRunPreferenceStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_training_run_preference_desk(store: TrainingRunPreferenceStore, clock: Clock) -> TrainingRunPreferenceDesk:
    return TrainingRunPreferenceDesk(
        store=store,
        validator=default_training_run_preference_validator(),
        clock=clock,
        journal=[],
    )


def training_run_preference_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.25
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_training_run_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("training-run-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def training_run_preference_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def summarize_evaluation_reviews_for_preference(items: list[EvaluationReview]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_training_run_preferences_from_review(items: list[EvaluationReview]) -> list[TrainingRunPreference]:
    out: list[TrainingRunPreference] = []
    for item in items:
        derived = new_training_run_preference(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def classify_training_run_preference(item: TrainingRunPreference) -> str:
    return pending_evaluation_segment_bucket(item.effective_total())
