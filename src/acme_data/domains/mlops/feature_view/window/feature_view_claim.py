"""Feature view claims: the record, its validation rules, stores, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.deployment.template.deployment_allocation import deployment_allocation_weight
from acme_data.domains.mlops.deployment.template.deployment_claim import DeploymentClaim
from acme_data.domains.mlops.shadow.plan.shadow_plan import normalize_shadow_plan_code
from acme_data.domains.mlops.shadow.plan.shadow_template import ShadowTemplate
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class FeatureViewClaimStatus(StrEnum):
    """Where a feature view claim is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class FeatureViewClaim:
    """A feature view claim. Its code is unique within a tenant."""

    code: str
    label: str
    unit: str
    sequence: int
    ratio: float
    null_ratio: float
    title: str
    batch_size: int
    tags: list[str]
    status: FeatureViewClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FeatureViewClaimStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: FeatureViewClaimStatus) -> bool:
        match self.status:
            case FeatureViewClaimStatus.PLANNED:
                match next_:
                    case FeatureViewClaimStatus.SCHEDULED | FeatureViewClaimStatus.IN_PROGRESS:
                        return True
                return False
            case FeatureViewClaimStatus.SCHEDULED:
                return next_ == FeatureViewClaimStatus.IN_PROGRESS or next_ == FeatureViewClaimStatus.CANCELLED
            case FeatureViewClaimStatus.IN_PROGRESS:
                return next_ == FeatureViewClaimStatus.COMPLETED or next_ == FeatureViewClaimStatus.CANCELLED
            case FeatureViewClaimStatus.COMPLETED:
                return next_ == FeatureViewClaimStatus.CANCELLED
        return False

    def move_to(self, next_: FeatureViewClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"feature view claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_exposure(self) -> float:
        return round(float(self.sequence) * self.null_ratio, 2)

    def copy(self) -> FeatureViewClaim:
        return FeatureViewClaim(
            code=self.code,
            label=self.label,
            unit=self.unit,
            sequence=self.sequence,
            ratio=self.ratio,
            null_ratio=self.null_ratio,
            title=self.title,
            batch_size=self.batch_size,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_feature_view_claim(code: str, label: str) -> FeatureViewClaim:
    """Starts a feature view claim in status planned."""
    return FeatureViewClaim(
        code=code,
        label=label,
        unit="",
        sequence=0,
        ratio=0.0,
        null_ratio=0.0,
        title="",
        batch_size=0,
        tags=[],
        status=FeatureViewClaimStatus.PLANNED,
    )


class FeatureViewClaimRule(Protocol):
    """A rule a feature view claim must pass. Check returns its problems, or none."""

    def check(self, item: FeatureViewClaim) -> list[str]: ...


@dataclass
class FeatureViewClaimSequenceRangeRule:
    min: int
    max: int

    def check(self, item: FeatureViewClaim) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class FeatureViewClaimRequiredUnitRule:
    message: str

    def check(self, item: FeatureViewClaim) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class FeatureViewClaimCodeLengthRule:
    max_length: int

    def check(self, item: FeatureViewClaim) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FeatureViewClaimTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: FeatureViewClaim) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class FeatureViewClaimValidator:
    """Runs every rule of a feature view claim."""

    rules: list[FeatureViewClaimRule]

    def validate(self, item: FeatureViewClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FeatureViewClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FeatureViewClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_feature_view_claim_validator() -> FeatureViewClaimValidator:
    return FeatureViewClaimValidator(
        rules=[FeatureViewClaimSequenceRangeRule(min=32, max=86400), FeatureViewClaimRequiredUnitRule(message="feature view claim needs this field"), FeatureViewClaimCodeLengthRule(max_length=3600), FeatureViewClaimTagsLimitRule(max_count=255, banned=["adaptive", "pending"])],
    )


class FeatureViewClaimStore(Protocol):
    """Keeps feature view claims by code."""

    def find(self, code: str) -> FeatureViewClaim | None: ...

    def save(self, item: FeatureViewClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FeatureViewClaim]: ...


@dataclass
class MemoryFeatureViewClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FeatureViewClaim]
    order: list[str]

    def find(self, code: str) -> FeatureViewClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FeatureViewClaim) -> None:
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

    def list(self) -> list[FeatureViewClaim]:
        out: list[FeatureViewClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_feature_view_claim_store() -> FeatureViewClaimStore:
    return MemoryFeatureViewClaimStore(items={}, order=[])


@dataclass
class CachedFeatureViewClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFeatureViewClaimStore
    entries: dict[str, FeatureViewClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FeatureViewClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FeatureViewClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FeatureViewClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FeatureViewClaim]:
        return self.inner.list()


def new_cached_feature_view_claim_store(
    inner: MemoryFeatureViewClaimStore,
    ttl: int,
    clock: Clock,
) -> FeatureViewClaimStore:
    return CachedFeatureViewClaimStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class FeatureViewClaimQuery:
    """Selects feature view claims. Empty fields match all."""

    unit: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: FeatureViewClaim) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FeatureViewClaim]) -> list[FeatureViewClaim]:
        matched: list[FeatureViewClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_feature_view_claims(store: FeatureViewClaimStore, query: FeatureViewClaimQuery) -> list[FeatureViewClaim]:
    return query.apply(store.list())


@dataclass
class FeatureViewClaimView:
    """How screens and exports show a feature view claim."""

    code: str
    label_text: str
    unit_text: str
    sequence: str
    ratio: str
    null_ratio: str
    title: str
    batch_size_text: str
    status_label: str


def to_feature_view_claim_view(item: FeatureViewClaim) -> FeatureViewClaimView:
    return FeatureViewClaimView(
        code=item.code,
        label_text=item.label,
        unit_text=item.unit,
        sequence=str(item.sequence),
        ratio=format(item.ratio, ".2f"),
        null_ratio=format(item.null_ratio, ".2f"),
        title=item.title,
        batch_size_text=str(item.batch_size),
        status_label=f"{item.status}".upper(),
    )


def to_feature_view_claim_views(items: list[FeatureViewClaim]) -> list[FeatureViewClaimView]:
    views: list[FeatureViewClaimView] = []
    for item in items:
        views.append(to_feature_view_claim_view(item))
    return views


def sum_feature_view_claim_view(view: FeatureViewClaimView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_ratio = float(view.ratio)
    parsed_null_ratio = float(view.null_ratio)
    return float(parsed_sequence) + parsed_ratio + parsed_null_ratio


def classify_feature_view_claim(score: float) -> str:
    """Names the band a feature view claim score falls in."""
    if score < 44.6:
        return "minimal"
    if score < 50.3:
        return "critical"
    if score < 65.5:
        return "ok"
    if score < 79.1:
        return "low"
    return "watch"


def feature_view_claim_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.58
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_deployment_claims_for_claim(items: list[DeploymentClaim]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_feature_view_claims_from_claim(items: list[DeploymentClaim]) -> list[FeatureViewClaim]:
    out: list[FeatureViewClaim] = []
    for item in items:
        derived = new_feature_view_claim(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def match_feature_view_claim(item: FeatureViewClaim) -> float:
    return deployment_allocation_weight(6, True)


def summarize_shadow_templates_for_claim(items: list[ShadowTemplate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_feature_view_claims_from_template(items: list[ShadowTemplate]) -> list[FeatureViewClaim]:
    out: list[FeatureViewClaim] = []
    for item in items:
        derived = new_feature_view_claim(item.code + "-draft", item.label())
        out.append(derived)
    return out


def resolve_feature_view_claim(item: FeatureViewClaim) -> str:
    return normalize_shadow_plan_code(item.code)
