"""Audit reviews: the record, its validation rules, stores, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.consent.budget.consent_budget import ConsentBudget
from acme_data.domains.governance.consent.budget.consent_score import normalize_consent_score_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class AuditReviewStatus(StrEnum):
    """Where a audit review is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class AuditReview:
    """A audit review. Its code is unique within a tenant."""

    code: str
    label: str
    active: bool
    contact_email: str
    floor_value: float
    window_days: int
    dataset_id: str
    status: AuditReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AuditReviewStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: AuditReviewStatus) -> bool:
        match self.status:
            case AuditReviewStatus.PROPOSED:
                return next_ == AuditReviewStatus.APPROVED or next_ == AuditReviewStatus.REJECTED
            case AuditReviewStatus.APPROVED:
                match next_:
                    case AuditReviewStatus.REJECTED | AuditReviewStatus.WITHDRAWN:
                        return True
                return False
            case AuditReviewStatus.REJECTED:
                return next_ == AuditReviewStatus.WITHDRAWN
        return False

    def move_to(self, next_: AuditReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"audit review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def net_volume(self) -> float:
        return round(float(self.window_days) * self.floor_value, 2)

    def copy(self) -> AuditReview:
        return AuditReview(
            code=self.code,
            label=self.label,
            active=self.active,
            contact_email=self.contact_email,
            floor_value=self.floor_value,
            window_days=self.window_days,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_audit_review(code: str, label: str) -> AuditReview:
    """Starts a audit review in status proposed."""
    return AuditReview(
        code=code,
        label=label,
        active=False,
        contact_email="",
        floor_value=0.0,
        window_days=0,
        dataset_id="",
        status=AuditReviewStatus.PROPOSED,
    )


class AuditReviewRule(Protocol):
    """A rule a audit review must pass. Check returns its problems, or none."""

    def check(self, item: AuditReview) -> list[str]: ...


@dataclass
class AuditReviewRequiredContactEmailRule:
    message: str

    def check(self, item: AuditReview) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class AuditReviewDatasetIdLengthRule:
    max_length: int

    def check(self, item: AuditReview) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AuditReviewContactEmailLengthRule:
    max_length: int

    def check(self, item: AuditReview) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AuditReviewLabelLengthRule:
    max_length: int

    def check(self, item: AuditReview) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AuditReviewAllowedDatasetIdRule:
    allowed: list[str]

    def check(self, item: AuditReview) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.dataset_id) in self.allowed:
            return [f"dataset id {item.dataset_id} is too long"]
        return []


@dataclass
class AuditReviewValidator:
    """Runs every rule of a audit review."""

    rules: list[AuditReviewRule]

    def validate(self, item: AuditReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AuditReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AuditReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_audit_review_validator() -> AuditReviewValidator:
    return AuditReviewValidator(
        rules=[AuditReviewRequiredContactEmailRule(message="audit review needs an entry"), AuditReviewDatasetIdLengthRule(max_length=1000), AuditReviewContactEmailLengthRule(max_length=64), AuditReviewLabelLengthRule(max_length=16), AuditReviewAllowedDatasetIdRule(allowed=["regional", "default"])],
    )


class AuditReviewStore(Protocol):
    """Keeps audit reviews by code."""

    def find(self, code: str) -> AuditReview | None: ...

    def save(self, item: AuditReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AuditReview]: ...


@dataclass
class MemoryAuditReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AuditReview]
    order: list[str]

    def find(self, code: str) -> AuditReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AuditReview) -> None:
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

    def list(self) -> list[AuditReview]:
        out: list[AuditReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_audit_review_store() -> AuditReviewStore:
    return MemoryAuditReviewStore(items={}, order=[])


@dataclass
class CachedAuditReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAuditReviewStore
    entries: dict[str, AuditReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AuditReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AuditReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AuditReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AuditReview]:
        return self.inner.list()


def new_cached_audit_review_store(inner: MemoryAuditReviewStore, ttl: int, clock: Clock) -> AuditReviewStore:
    return CachedAuditReviewStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AuditReviewQuery:
    """Selects audit reviews. Empty fields match all."""

    label: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: AuditReview) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AuditReview]) -> list[AuditReview]:
        matched: list[AuditReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_audit_reviews(store: AuditReviewStore, query: AuditReviewQuery) -> list[AuditReview]:
    return query.apply(store.list())


class AuditReviewFactor(Protocol):
    """One step of the audit review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AuditReview, value: float) -> float: ...


@dataclass
class PercentAuditReviewAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AuditReview, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingAuditReviewAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AuditReview, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumAuditReviewAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AuditReview, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class AuditReviewFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: AuditReview, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class LabelAuditReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: AuditReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class AuditReviewEngine:
    """Runs the audit review steps in order and keeps a trace of each."""

    steps: list[AuditReviewFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AuditReview) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AuditReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_audit_review_engine() -> AuditReviewEngine:
    return AuditReviewEngine(
        steps=[PercentAuditReviewAdjuster(percent=9.0), RoundingAuditReviewAdjuster(step=0.5), MinimumAuditReviewAdjuster(minimum=42.2), AuditReviewFloorValueOffsetAdjuster(weight=1.6), LabelAuditReviewAdjuster(factors={"online": 1.29})],
        trace=[],
        floor=2.1,
        ceiling=34880.3,
    )


@dataclass
class AuditReviewView:
    """How screens and exports show a audit review."""

    code: str
    label_text: str
    active_text: str
    contact_email: str
    floor_value: str
    window_days: str
    dataset_id: str
    status_label: str


def to_audit_review_view(item: AuditReview) -> AuditReviewView:
    return AuditReviewView(
        code=item.code,
        label_text=truncate(item.label, 64),
        active_text=f"{item.active}",
        contact_email=item.contact_email,
        floor_value=format(item.floor_value, ".2f"),
        window_days=str(item.window_days),
        dataset_id=item.dataset_id,
        status_label=f"{item.status}".upper(),
    )


def to_audit_review_views(items: list[AuditReview]) -> list[AuditReviewView]:
    views: list[AuditReviewView] = []
    for item in items:
        views.append(to_audit_review_view(item))
    return views


def sum_audit_review_view(view: AuditReviewView) -> float:
    parsed_floor_value = float(view.floor_value)
    parsed_window_days = int(view.window_days)
    return parsed_floor_value + float(parsed_window_days)


def classify_audit_review(score: float) -> str:
    """Names the band a audit review score falls in."""
    if score < 10.4:
        return "elevated"
    if score < 72.8:
        return "watch"
    return "medium"


def normalize_audit_review_code(code: str) -> str:
    """Puts a audit review code in its canonical AR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AR-"):
        return clean
    return f"AR-{clean.replace(' ', '-')}"


def merge_audit_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_consent_budgets_for_review(items: list[ConsentBudget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_audit_reviews_from_budget(items: list[ConsentBudget]) -> list[AuditReview]:
    out: list[AuditReview] = []
    for item in items:
        derived = new_audit_review(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def assign_audit_review(item: AuditReview) -> str:
    return normalize_consent_score_code(item.code)
