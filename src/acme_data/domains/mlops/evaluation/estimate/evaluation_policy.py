"""Evaluation policies: the record, its validation rules, stores, views, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.feature_view.window.feature_view_claim import classify_feature_view_claim
from acme_data.domains.mlops.feature_view.window.feature_view_window import FeatureViewWindow
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize, truncate


class EvaluationPolicyStatus(StrEnum):
    """Where a evaluation policy is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class EvaluationPolicy:
    """A evaluation policy. Its code is unique within a tenant."""

    code: str
    label: str
    approved: bool
    active: bool
    capacity: int
    freshness_hours: int
    limit: int
    name: str
    margin: float
    status: EvaluationPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case EvaluationPolicyStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: EvaluationPolicyStatus) -> bool:
        match self.status:
            case EvaluationPolicyStatus.REQUESTED:
                return next_ == EvaluationPolicyStatus.EXPIRED
            case EvaluationPolicyStatus.GRANTED:
                match next_:
                    case EvaluationPolicyStatus.REVOKED | EvaluationPolicyStatus.EXPIRED:
                        return True
                return False
            case EvaluationPolicyStatus.REVOKED:
                return next_ == EvaluationPolicyStatus.EXPIRED
        return False

    def move_to(self, next_: EvaluationPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"evaluation policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_value(self) -> float:
        return round(self.margin + float(self.limit), 2)

    def copy(self) -> EvaluationPolicy:
        return EvaluationPolicy(
            code=self.code,
            label=self.label,
            approved=self.approved,
            active=self.active,
            capacity=self.capacity,
            freshness_hours=self.freshness_hours,
            limit=self.limit,
            name=self.name,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_evaluation_policy(code: str, label: str) -> EvaluationPolicy:
    """Starts a evaluation policy in status requested."""
    return EvaluationPolicy(
        code=code,
        label=label,
        approved=False,
        active=False,
        capacity=0,
        freshness_hours=0,
        limit=0,
        name="",
        margin=0.0,
        status=EvaluationPolicyStatus.REQUESTED,
    )


class EvaluationPolicyRule(Protocol):
    """A rule a evaluation policy must pass. Check returns its problems, or none."""

    def check(self, item: EvaluationPolicy) -> list[str]: ...


@dataclass
class EvaluationPolicyAllowedNameRule:
    allowed: list[str]

    def check(self, item: EvaluationPolicy) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is below minimum"]
        return []


@dataclass
class EvaluationPolicyCodeLengthRule:
    max_length: int

    def check(self, item: EvaluationPolicy) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class EvaluationPolicyLabelLengthRule:
    max_length: int

    def check(self, item: EvaluationPolicy) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class EvaluationPolicyLimitRangeRule:
    min: int
    max: int

    def check(self, item: EvaluationPolicy) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class EvaluationPolicyRequiredLabelRule:
    message: str

    def check(self, item: EvaluationPolicy) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class EvaluationPolicyValidator:
    """Runs every rule of a evaluation policy."""

    rules: list[EvaluationPolicyRule]

    def validate(self, item: EvaluationPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: EvaluationPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[EvaluationPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_evaluation_policy_validator() -> EvaluationPolicyValidator:
    return EvaluationPolicyValidator(
        rules=[EvaluationPolicyAllowedNameRule(allowed=["tiered", "adaptive"]), EvaluationPolicyCodeLengthRule(max_length=80), EvaluationPolicyLabelLengthRule(max_length=16), EvaluationPolicyLimitRangeRule(min=16, max=64), EvaluationPolicyRequiredLabelRule(message="evaluation policy needs a value")],
    )


class EvaluationPolicyStore(Protocol):
    """Keeps evaluation policies by code."""

    def find(self, code: str) -> EvaluationPolicy | None: ...

    def save(self, item: EvaluationPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[EvaluationPolicy]: ...


@dataclass
class MemoryEvaluationPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, EvaluationPolicy]
    order: list[str]

    def find(self, code: str) -> EvaluationPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: EvaluationPolicy) -> None:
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

    def list(self) -> list[EvaluationPolicy]:
        out: list[EvaluationPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_evaluation_policy_store() -> EvaluationPolicyStore:
    return MemoryEvaluationPolicyStore(items={}, order=[])


@dataclass
class CachedEvaluationPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryEvaluationPolicyStore
    entries: dict[str, EvaluationPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> EvaluationPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> EvaluationPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: EvaluationPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[EvaluationPolicy]:
        return self.inner.list()


def new_cached_evaluation_policy_store(
    inner: MemoryEvaluationPolicyStore,
    ttl: int,
    clock: Clock,
) -> EvaluationPolicyStore:
    return CachedEvaluationPolicyStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class EvaluationPolicyQuery:
    """Selects evaluation policies. Empty fields match all."""

    label: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: EvaluationPolicy) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[EvaluationPolicy]) -> list[EvaluationPolicy]:
        matched: list[EvaluationPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_evaluation_policies(store: EvaluationPolicyStore, query: EvaluationPolicyQuery) -> list[EvaluationPolicy]:
    return query.apply(store.list())


@dataclass
class EvaluationPolicyView:
    """How screens and exports show a evaluation policy."""

    code: str
    label: str
    approved: str
    active_text: str
    capacity: str
    freshness_hours: str
    limit_text: str
    name_text: str
    margin_text: str
    status_label: str


def to_evaluation_policy_view(item: EvaluationPolicy) -> EvaluationPolicyView:
    return EvaluationPolicyView(
        code=item.code,
        label=item.label,
        approved=f"{item.approved}",
        active_text=f"{item.active}",
        capacity=str(item.capacity),
        freshness_hours=str(item.freshness_hours),
        limit_text=str(item.limit),
        name_text=truncate(item.name, 40),
        margin_text=format(item.margin, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_evaluation_policy_views(items: list[EvaluationPolicy]) -> list[EvaluationPolicyView]:
    views: list[EvaluationPolicyView] = []
    for item in items:
        views.append(to_evaluation_policy_view(item))
    return views


def sum_evaluation_policy_view(view: EvaluationPolicyView) -> float:
    parsed_capacity = int(view.capacity)
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_limit = int(view.limit_text)
    return float(parsed_capacity) + float(parsed_freshness_hours) + float(parsed_limit)


@dataclass
class EvaluationPolicyService:
    """Moves evaluation policies through their life cycle and keeps a journal of what it did."""

    store: EvaluationPolicyStore
    validator: EvaluationPolicyValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"evaluation policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(EvaluationPolicyStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"evaluation policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(EvaluationPolicyStatus.EXPIRED)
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


def new_evaluation_policy_service(store: EvaluationPolicyStore, clock: Clock) -> EvaluationPolicyService:
    return EvaluationPolicyService(
        store=store,
        validator=default_evaluation_policy_validator(),
        clock=clock,
        journal=[],
    )


def merge_evaluation_policy_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_evaluation_policy(score: float) -> str:
    """Names the band a evaluation policy score falls in."""
    if score < 39.7:
        return "medium"
    if score < 40.9:
        return "elevated"
    if score < 51.4:
        return "high"
    return "minimal"


def evaluation_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 60247.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 60247.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_evaluation_policy_code(code: str) -> str:
    """Puts a evaluation policy code in its canonical EP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("EP-"):
        return clean
    return f"EP-{clean.replace(' ', '-')}"


def summarize_feature_view_windows_for_policy(items: list[FeatureViewWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_evaluation_policies_from_window(items: list[FeatureViewWindow]) -> list[EvaluationPolicy]:
    out: list[EvaluationPolicy] = []
    for item in items:
        derived = new_evaluation_policy(item.code + "-plan", item.label())
        out.append(derived)
    return out


def match_evaluation_policy(item: EvaluationPolicy) -> str:
    return classify_feature_view_claim(item.effective_value())
