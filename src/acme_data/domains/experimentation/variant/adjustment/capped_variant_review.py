"""Capped variant reviews: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedVariantReviewStatus(StrEnum):
    """Where a capped variant review is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class CappedVariantReview:
    """One capped variant review, with what the planners need to act on it."""

    code: str
    name: str
    margin: float
    maximum: float
    grace_days: int
    created_at: int
    capacity: int
    external_ref: str
    updated_at: int
    dataset_id: str
    status: CappedVariantReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedVariantReviewStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: CappedVariantReviewStatus) -> bool:
        match self.status:
            case CappedVariantReviewStatus.OPEN:
                match next_:
                    case CappedVariantReviewStatus.IN_REVIEW | CappedVariantReviewStatus.ARCHIVED:
                        return True
                return False
            case CappedVariantReviewStatus.IN_REVIEW:
                match next_:
                    case CappedVariantReviewStatus.RESOLVED | CappedVariantReviewStatus.ARCHIVED:
                        return True
                return False
            case CappedVariantReviewStatus.RESOLVED:
                return next_ == CappedVariantReviewStatus.REOPENED or next_ == CappedVariantReviewStatus.ARCHIVED
            case CappedVariantReviewStatus.REOPENED:
                return next_ == CappedVariantReviewStatus.ARCHIVED
        return False

    def move_to(self, next_: CappedVariantReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped variant review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def effective_volume(self) -> float:
        return round(self.maximum + float(self.grace_days), 2)

    def copy(self) -> CappedVariantReview:
        return CappedVariantReview(
            code=self.code,
            name=self.name,
            margin=self.margin,
            maximum=self.maximum,
            grace_days=self.grace_days,
            created_at=self.created_at,
            capacity=self.capacity,
            external_ref=self.external_ref,
            updated_at=self.updated_at,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_capped_variant_review(code: str, name: str) -> CappedVariantReview:
    """Starts a capped variant review in status open."""
    return CappedVariantReview(
        code=code,
        name=name,
        margin=0.0,
        maximum=0.0,
        grace_days=0,
        created_at=0,
        capacity=0,
        external_ref="",
        updated_at=0,
        dataset_id="",
        status=CappedVariantReviewStatus.OPEN,
    )


class CappedVariantReviewRule(Protocol):
    """A rule a capped variant review must pass. Check returns its problems, or none."""

    def check(self, item: CappedVariantReview) -> list[str]: ...


@dataclass
class CappedVariantReviewDatasetIdLengthRule:
    max_length: int

    def check(self, item: CappedVariantReview) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedVariantReviewRequiredNameRule:
    message: str

    def check(self, item: CappedVariantReview) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedVariantReviewCodePrefixRule:
    prefix: str

    def check(self, item: CappedVariantReview) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedVariantReviewValidator:
    """Runs every rule of a capped variant review."""

    rules: list[CappedVariantReviewRule]

    def validate(self, item: CappedVariantReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedVariantReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedVariantReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_variant_review_validator() -> CappedVariantReviewValidator:
    return CappedVariantReviewValidator(
        rules=[CappedVariantReviewDatasetIdLengthRule(max_length=120), CappedVariantReviewRequiredNameRule(message="capped variant review needs this field"), CappedVariantReviewCodePrefixRule(prefix="REF")],
    )


class CappedVariantReviewStore(Protocol):
    """Keeps capped variant reviews by code."""

    def find(self, code: str) -> CappedVariantReview | None: ...

    def save(self, item: CappedVariantReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedVariantReview]: ...


@dataclass
class MemoryCappedVariantReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedVariantReview]
    order: list[str]

    def find(self, code: str) -> CappedVariantReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedVariantReview) -> None:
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

    def list(self) -> list[CappedVariantReview]:
        out: list[CappedVariantReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_variant_review_store() -> CappedVariantReviewStore:
    return MemoryCappedVariantReviewStore(items={}, order=[])


@dataclass
class CachedCappedVariantReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedVariantReviewStore
    entries: dict[str, CappedVariantReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedVariantReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedVariantReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedVariantReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedVariantReview]:
        return self.inner.list()


def new_cached_capped_variant_review_store(
    inner: MemoryCappedVariantReviewStore,
    ttl: int,
    clock: Clock,
) -> CappedVariantReviewStore:
    return CachedCappedVariantReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedVariantReviewQuery:
    """Selects capped variant reviews. Empty fields match all."""

    name: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedVariantReview) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedVariantReview]) -> list[CappedVariantReview]:
        matched: list[CappedVariantReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_variant_reviews(
    store: CappedVariantReviewStore,
    query: CappedVariantReviewQuery,
) -> list[CappedVariantReview]:
    return query.apply(store.list())


@dataclass
class CappedVariantReviewReport:
    """Totals of capped variant reviews by name."""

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


def build_capped_variant_review_report(
    title: str,
    items: list[CappedVariantReview],
    clock: Clock,
) -> CappedVariantReviewReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_volume()
        counts[key] = counts.get(key, 0) + 1
    return CappedVariantReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CappedVariantReviewWorkflow:
    """Moves capped variant reviews through their life cycle and keeps a journal of what it did."""

    store: CappedVariantReviewStore
    validator: CappedVariantReviewValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped variant review {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedVariantReviewStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped variant review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedVariantReviewStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_capped_variant_review_workflow(
    store: CappedVariantReviewStore,
    clock: Clock,
) -> CappedVariantReviewWorkflow:
    return CappedVariantReviewWorkflow(
        store=store,
        validator=default_capped_variant_review_validator(),
        clock=clock,
        journal=[],
    )


def capped_variant_review_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.18
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def capped_variant_review_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 40528.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 40528.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_capped_variant_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-variant-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def capped_variant_review_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
