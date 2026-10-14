"""Default join path reviews: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class DefaultJoinPathReviewStatus(StrEnum):
    """Where a default join path review is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class DefaultJoinPathReview:
    """A default join path review. Its code is unique within a tenant."""

    code: str
    label: str
    dataset_id: str
    column: str
    attempts: int
    ceiling: float
    approved: bool
    job_id: str
    source: str
    owner_id: str
    drift: float
    status: DefaultJoinPathReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultJoinPathReviewStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: DefaultJoinPathReviewStatus) -> bool:
        match self.status:
            case DefaultJoinPathReviewStatus.PROPOSED:
                match next_:
                    case DefaultJoinPathReviewStatus.APPROVED | DefaultJoinPathReviewStatus.REJECTED:
                        return True
                return False
            case DefaultJoinPathReviewStatus.APPROVED:
                match next_:
                    case DefaultJoinPathReviewStatus.REJECTED:
                        return True
                return False
            case DefaultJoinPathReviewStatus.REJECTED:
                return next_ == DefaultJoinPathReviewStatus.WITHDRAWN
        return False

    def move_to(self, next_: DefaultJoinPathReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default join path review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'default join path review'} {self.code}"

    def net_load(self) -> float:
        return round(float(self.attempts) * self.ceiling, 2)

    def copy(self) -> DefaultJoinPathReview:
        return DefaultJoinPathReview(
            code=self.code,
            label=self.label,
            dataset_id=self.dataset_id,
            column=self.column,
            attempts=self.attempts,
            ceiling=self.ceiling,
            approved=self.approved,
            job_id=self.job_id,
            source=self.source,
            owner_id=self.owner_id,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_default_join_path_review(code: str, label: str) -> DefaultJoinPathReview:
    """Starts a default join path review in status proposed."""
    return DefaultJoinPathReview(
        code=code,
        label=label,
        dataset_id="",
        column="",
        attempts=0,
        ceiling=0.0,
        approved=False,
        job_id="",
        source="",
        owner_id="",
        drift=0.0,
        status=DefaultJoinPathReviewStatus.PROPOSED,
    )


class DefaultJoinPathReviewRule(Protocol):
    """A rule a default join path review must pass. Check returns its problems, or none."""

    def check(self, item: DefaultJoinPathReview) -> list[str]: ...


@dataclass
class DefaultJoinPathReviewRequiredLabelRule:
    message: str

    def check(self, item: DefaultJoinPathReview) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultJoinPathReviewApprovedGuardRule:
    limit: int

    def check(self, item: DefaultJoinPathReview) -> list[str]:
        if item.approved and item.attempts > self.limit:
            return [f"attempts {item.attempts} exceeds {self.limit} while approved"]
        return []


@dataclass
class DefaultJoinPathReviewRequiredCodeRule:
    message: str

    def check(self, item: DefaultJoinPathReview) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultJoinPathReviewAllowedDatasetIdRule:
    allowed: list[str]

    def check(self, item: DefaultJoinPathReview) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.dataset_id) in self.allowed:
            return [f"dataset id {item.dataset_id} is above maximum"]
        return []


@dataclass
class DefaultJoinPathReviewCeilingRangeRule:
    min: float
    max: float

    def check(self, item: DefaultJoinPathReview) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class DefaultJoinPathReviewValidator:
    """Runs every rule of a default join path review."""

    rules: list[DefaultJoinPathReviewRule]

    def validate(self, item: DefaultJoinPathReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultJoinPathReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultJoinPathReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_join_path_review_validator() -> DefaultJoinPathReviewValidator:
    return DefaultJoinPathReviewValidator(
        rules=[DefaultJoinPathReviewRequiredLabelRule(message="default join path review needs this field"), DefaultJoinPathReviewApprovedGuardRule(limit=80), DefaultJoinPathReviewRequiredCodeRule(message="default join path review needs this field"), DefaultJoinPathReviewAllowedDatasetIdRule(allowed=["lenient", "default"]), DefaultJoinPathReviewCeilingRangeRule(min=5.8, max=1967.9)],
    )


class DefaultJoinPathReviewStore(Protocol):
    """Keeps default join path reviews by code."""

    def find(self, code: str) -> DefaultJoinPathReview | None: ...

    def save(self, item: DefaultJoinPathReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultJoinPathReview]: ...


@dataclass
class MemoryDefaultJoinPathReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultJoinPathReview]
    order: list[str]

    def find(self, code: str) -> DefaultJoinPathReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultJoinPathReview) -> None:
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

    def list(self) -> list[DefaultJoinPathReview]:
        out: list[DefaultJoinPathReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_join_path_review_store() -> DefaultJoinPathReviewStore:
    return MemoryDefaultJoinPathReviewStore(items={}, order=[])


@dataclass
class CachedDefaultJoinPathReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultJoinPathReviewStore
    entries: dict[str, DefaultJoinPathReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultJoinPathReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultJoinPathReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultJoinPathReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultJoinPathReview]:
        return self.inner.list()


def new_cached_default_join_path_review_store(
    inner: MemoryDefaultJoinPathReviewStore,
    ttl: int,
    clock: Clock,
) -> DefaultJoinPathReviewStore:
    return CachedDefaultJoinPathReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultJoinPathReviewQuery:
    """Selects default join path reviews. Empty fields match all."""

    source: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultJoinPathReview) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultJoinPathReview]) -> list[DefaultJoinPathReview]:
        matched: list[DefaultJoinPathReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_join_path_reviews(
    store: DefaultJoinPathReviewStore,
    query: DefaultJoinPathReviewQuery,
) -> list[DefaultJoinPathReview]:
    return query.apply(store.list())


@dataclass
class DefaultJoinPathReviewView:
    """How screens and exports show a default join path review."""

    code: str
    label: str
    dataset_id: str
    column: str
    attempts: str
    ceiling: str
    approved: str
    job_id: str
    source: str
    owner_id: str
    drift_text: str
    status_label: str


def to_default_join_path_review_view(item: DefaultJoinPathReview) -> DefaultJoinPathReviewView:
    return DefaultJoinPathReviewView(
        code=item.code,
        label=item.label,
        dataset_id=truncate(item.dataset_id, 40),
        column=truncate(item.column, 120),
        attempts=str(item.attempts),
        ceiling=format(item.ceiling, ".2f"),
        approved=f"{item.approved}",
        job_id=item.job_id,
        source=item.source,
        owner_id=item.owner_id,
        drift_text=format(item.drift, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_default_join_path_review_views(items: list[DefaultJoinPathReview]) -> list[DefaultJoinPathReviewView]:
    views: list[DefaultJoinPathReviewView] = []
    for item in items:
        views.append(to_default_join_path_review_view(item))
    return views


def sum_default_join_path_review_view(view: DefaultJoinPathReviewView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_ceiling = float(view.ceiling)
    parsed_drift = float(view.drift_text)
    return float(parsed_attempts) + parsed_ceiling + parsed_drift


@dataclass
class DefaultJoinPathReviewWorkflow:
    """Moves default join path reviews through their life cycle and keeps a journal of what it did."""

    store: DefaultJoinPathReviewStore
    validator: DefaultJoinPathReviewValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default join path review {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultJoinPathReviewStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default join path review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultJoinPathReviewStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_default_join_path_review_workflow(
    store: DefaultJoinPathReviewStore,
    clock: Clock,
) -> DefaultJoinPathReviewWorkflow:
    return DefaultJoinPathReviewWorkflow(
        store=store,
        validator=default_default_join_path_review_validator(),
        clock=clock,
        journal=[],
    )


def default_join_path_review_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.66
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def default_join_path_review_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
