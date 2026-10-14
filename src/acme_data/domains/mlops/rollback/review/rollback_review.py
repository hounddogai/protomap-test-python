"""Rollback reviews: the record, its validation rules, stores, views, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.training_run.summary.legacy_training_run_audit import LegacyTrainingRunAudit
from acme_data.domains.mlops.training_run.summary.training_run_reservation import classify_training_run_reservation
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RollbackReviewStatus(StrEnum):
    """Where a rollback review is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RollbackReview:
    """One rollback review, with what the planners need to act on it."""

    code: str
    label: str
    ratio: float
    watermark: int
    attributes: dict[str, str]
    capacity: int
    status: RollbackReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollbackReviewStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RollbackReviewStatus) -> bool:
        match self.status:
            case RollbackReviewStatus.PROPOSED:
                match next_:
                    case RollbackReviewStatus.APPROVED:
                        return True
                return False
            case RollbackReviewStatus.APPROVED:
                match next_:
                    case RollbackReviewStatus.REJECTED | RollbackReviewStatus.WITHDRAWN:
                        return True
                return False
            case RollbackReviewStatus.REJECTED:
                match next_:
                    case RollbackReviewStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: RollbackReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rollback review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_value(self) -> float:
        return round(float(self.watermark) * self.ratio, 2)

    def copy(self) -> RollbackReview:
        return RollbackReview(
            code=self.code,
            label=self.label,
            ratio=self.ratio,
            watermark=self.watermark,
            attributes=self.attributes,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_rollback_review(code: str, label: str) -> RollbackReview:
    """Starts a rollback review in status proposed."""
    return RollbackReview(
        code=code,
        label=label,
        ratio=0.0,
        watermark=0,
        attributes={},
        capacity=0,
        status=RollbackReviewStatus.PROPOSED,
    )


class RollbackReviewRule(Protocol):
    """A rule a rollback review must pass. Check returns its problems, or none."""

    def check(self, item: RollbackReview) -> list[str]: ...


@dataclass
class RollbackReviewWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: RollbackReview) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class RollbackReviewRequiredCodeRule:
    message: str

    def check(self, item: RollbackReview) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollbackReviewRequiredLabelRule:
    message: str

    def check(self, item: RollbackReview) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RollbackReviewCapacityRangeRule:
    min: int
    max: int

    def check(self, item: RollbackReview) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class RollbackReviewValidator:
    """Runs every rule of a rollback review."""

    rules: list[RollbackReviewRule]

    def validate(self, item: RollbackReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollbackReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollbackReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rollback_review_validator() -> RollbackReviewValidator:
    return RollbackReviewValidator(
        rules=[RollbackReviewWatermarkRangeRule(min=120, max=86400), RollbackReviewRequiredCodeRule(message="rollback review needs a value"), RollbackReviewRequiredLabelRule(message="rollback review needs a value"), RollbackReviewCapacityRangeRule(min=64, max=120)],
    )


class RollbackReviewStore(Protocol):
    """Keeps rollback reviews by code."""

    def find(self, code: str) -> RollbackReview | None: ...

    def save(self, item: RollbackReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollbackReview]: ...


@dataclass
class MemoryRollbackReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollbackReview]
    order: list[str]

    def find(self, code: str) -> RollbackReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollbackReview) -> None:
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

    def list(self) -> list[RollbackReview]:
        out: list[RollbackReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rollback_review_store() -> RollbackReviewStore:
    return MemoryRollbackReviewStore(items={}, order=[])


@dataclass
class CachedRollbackReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollbackReviewStore
    entries: dict[str, RollbackReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollbackReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollbackReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollbackReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollbackReview]:
        return self.inner.list()


def new_cached_rollback_review_store(
    inner: MemoryRollbackReviewStore,
    ttl: int,
    clock: Clock,
) -> RollbackReviewStore:
    return CachedRollbackReviewStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RollbackReviewQuery:
    """Selects rollback reviews. Empty fields match all."""

    label: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollbackReview) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollbackReview]) -> list[RollbackReview]:
        matched: list[RollbackReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rollback_reviews(store: RollbackReviewStore, query: RollbackReviewQuery) -> list[RollbackReview]:
    return query.apply(store.list())


@dataclass
class RollbackReviewView:
    """How screens and exports show a rollback review."""

    code_text: str
    label: str
    ratio: str
    watermark: str
    capacity_text: str
    status_label: str


def to_rollback_review_view(item: RollbackReview) -> RollbackReviewView:
    return RollbackReviewView(
        code_text=item.code,
        label=item.label,
        ratio=format(item.ratio, ".2f"),
        watermark=str(item.watermark),
        capacity_text=str(item.capacity),
        status_label=f"{item.status}".upper(),
    )


def to_rollback_review_views(items: list[RollbackReview]) -> list[RollbackReviewView]:
    views: list[RollbackReviewView] = []
    for item in items:
        views.append(to_rollback_review_view(item))
    return views


def sum_rollback_review_view(view: RollbackReviewView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_watermark = int(view.watermark)
    parsed_capacity = int(view.capacity_text)
    return parsed_ratio + float(parsed_watermark) + float(parsed_capacity)


@dataclass
class RollbackReviewWorkflow:
    """Moves rollback reviews through their life cycle and keeps a journal of what it did."""

    store: RollbackReviewStore
    validator: RollbackReviewValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rollback review {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollbackReviewStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rollback review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollbackReviewStatus.WITHDRAWN)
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


def new_rollback_review_workflow(store: RollbackReviewStore, clock: Clock) -> RollbackReviewWorkflow:
    return RollbackReviewWorkflow(
        store=store,
        validator=default_rollback_review_validator(),
        clock=clock,
        journal=[],
    )


def rollback_review_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.33
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_rollback_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rollback-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_rollback_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_legacy_training_run_audits_for_review(items: list[LegacyTrainingRunAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_rollback_reviews_from_audit(items: list[LegacyTrainingRunAudit]) -> list[RollbackReview]:
    out: list[RollbackReview] = []
    for item in items:
        derived = new_rollback_review(item.code + "-copy", item.label())
        out.append(derived)
    return out


def resolve_rollback_review(item: RollbackReview) -> str:
    return classify_training_run_reservation(item.projected_value())
