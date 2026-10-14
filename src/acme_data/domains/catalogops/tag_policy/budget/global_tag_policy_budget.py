"""Global tag policy budgets: the record, its validation rules, stores, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.domain.review.default_domain_summary import DefaultDomainSummary
from acme_data.domains.catalogops.domain.review.domain_ledger import domain_ledger_bucket
from acme_data.domains.catalogops.steward.steward_snapshot.fallback_steward_score import FallbackStewardScore
from acme_data.domains.catalogops.steward.steward_snapshot.steward_target import steward_target_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class GlobalTagPolicyBudgetStatus(StrEnum):
    """Where a global tag policy budget is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class GlobalTagPolicyBudget:
    """The record of a global tag policy budget and its current status."""

    code: str
    title: str
    tags: list[str]
    active: bool
    partition: str
    row_count: int
    sample_rate: float
    ends_at: int
    duration_minutes: int
    source: str
    notes: str
    status: GlobalTagPolicyBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalTagPolicyBudgetStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: GlobalTagPolicyBudgetStatus) -> bool:
        match self.status:
            case GlobalTagPolicyBudgetStatus.PROPOSED:
                match next_:
                    case GlobalTagPolicyBudgetStatus.APPROVED:
                        return True
                return False
            case GlobalTagPolicyBudgetStatus.APPROVED:
                return next_ == GlobalTagPolicyBudgetStatus.REJECTED
            case GlobalTagPolicyBudgetStatus.REJECTED:
                match next_:
                    case GlobalTagPolicyBudgetStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalTagPolicyBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global tag policy budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_exposure(self) -> float:
        return round(float(self.duration_minutes) - self.sample_rate, 2)

    def copy(self) -> GlobalTagPolicyBudget:
        return GlobalTagPolicyBudget(
            code=self.code,
            title=self.title,
            tags=self.tags,
            active=self.active,
            partition=self.partition,
            row_count=self.row_count,
            sample_rate=self.sample_rate,
            ends_at=self.ends_at,
            duration_minutes=self.duration_minutes,
            source=self.source,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_global_tag_policy_budget(code: str, title: str) -> GlobalTagPolicyBudget:
    """Starts a global tag policy budget in status proposed."""
    return GlobalTagPolicyBudget(
        code=code,
        title=title,
        tags=[],
        active=False,
        partition="",
        row_count=0,
        sample_rate=0.0,
        ends_at=0,
        duration_minutes=0,
        source="",
        notes="",
        status=GlobalTagPolicyBudgetStatus.PROPOSED,
    )


class GlobalTagPolicyBudgetRule(Protocol):
    """A rule a global tag policy budget must pass. Check returns its problems, or none."""

    def check(self, item: GlobalTagPolicyBudget) -> list[str]: ...


@dataclass
class GlobalTagPolicyBudgetTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: GlobalTagPolicyBudget) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class GlobalTagPolicyBudgetRequiredSourceRule:
    message: str

    def check(self, item: GlobalTagPolicyBudget) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalTagPolicyBudgetCodePrefixRule:
    prefix: str

    def check(self, item: GlobalTagPolicyBudget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalTagPolicyBudgetAllowedTitleRule:
    allowed: list[str]

    def check(self, item: GlobalTagPolicyBudget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is duplicated"]
        return []


@dataclass
class GlobalTagPolicyBudgetRequiredPartitionRule:
    message: str

    def check(self, item: GlobalTagPolicyBudget) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalTagPolicyBudgetValidator:
    """Runs every rule of a global tag policy budget."""

    rules: list[GlobalTagPolicyBudgetRule]

    def validate(self, item: GlobalTagPolicyBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalTagPolicyBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalTagPolicyBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_tag_policy_budget_validator() -> GlobalTagPolicyBudgetValidator:
    return GlobalTagPolicyBudgetValidator(
        rules=[GlobalTagPolicyBudgetTagsLimitRule(max_count=3600, banned=["primary", "seasonal"]), GlobalTagPolicyBudgetRequiredSourceRule(message="global tag policy budget needs an entry"), GlobalTagPolicyBudgetCodePrefixRule(prefix="REF"), GlobalTagPolicyBudgetAllowedTitleRule(allowed=["weighted"]), GlobalTagPolicyBudgetRequiredPartitionRule(message="global tag policy budget needs this field")],
    )


class GlobalTagPolicyBudgetStore(Protocol):
    """Keeps global tag policy budgets by code."""

    def find(self, code: str) -> GlobalTagPolicyBudget | None: ...

    def save(self, item: GlobalTagPolicyBudget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalTagPolicyBudget]: ...


@dataclass
class MemoryGlobalTagPolicyBudgetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalTagPolicyBudget]
    order: list[str]

    def find(self, code: str) -> GlobalTagPolicyBudget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalTagPolicyBudget) -> None:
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

    def list(self) -> list[GlobalTagPolicyBudget]:
        out: list[GlobalTagPolicyBudget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_tag_policy_budget_store() -> GlobalTagPolicyBudgetStore:
    return MemoryGlobalTagPolicyBudgetStore(items={}, order=[])


@dataclass
class CachedGlobalTagPolicyBudgetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalTagPolicyBudgetStore
    entries: dict[str, GlobalTagPolicyBudget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalTagPolicyBudget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalTagPolicyBudget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalTagPolicyBudget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalTagPolicyBudget]:
        return self.inner.list()


def new_cached_global_tag_policy_budget_store(
    inner: MemoryGlobalTagPolicyBudgetStore,
    ttl: int,
    clock: Clock,
) -> GlobalTagPolicyBudgetStore:
    return CachedGlobalTagPolicyBudgetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalTagPolicyBudgetQuery:
    """Selects global tag policy budgets. Empty fields match all."""

    source: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalTagPolicyBudget) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalTagPolicyBudget]) -> list[GlobalTagPolicyBudget]:
        matched: list[GlobalTagPolicyBudget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_tag_policy_budgets(
    store: GlobalTagPolicyBudgetStore,
    query: GlobalTagPolicyBudgetQuery,
) -> list[GlobalTagPolicyBudget]:
    return query.apply(store.list())


@dataclass
class GlobalTagPolicyBudgetView:
    """How screens and exports show a global tag policy budget."""

    code: str
    title: str
    active_text: str
    partition: str
    row_count: str
    sample_rate: str
    ends_at: str
    duration_minutes_text: str
    source: str
    notes: str
    status_label: str


def to_global_tag_policy_budget_view(item: GlobalTagPolicyBudget) -> GlobalTagPolicyBudgetView:
    return GlobalTagPolicyBudgetView(
        code=item.code,
        title=truncate(item.title, 80),
        active_text=f"{item.active}",
        partition=item.partition,
        row_count=str(item.row_count),
        sample_rate=format(item.sample_rate, ".2f"),
        ends_at=str(item.ends_at),
        duration_minutes_text=str(item.duration_minutes),
        source=item.source,
        notes=truncate(item.notes, 120),
        status_label=f"{item.status}".upper(),
    )


def to_global_tag_policy_budget_views(items: list[GlobalTagPolicyBudget]) -> list[GlobalTagPolicyBudgetView]:
    views: list[GlobalTagPolicyBudgetView] = []
    for item in items:
        views.append(to_global_tag_policy_budget_view(item))
    return views


def sum_global_tag_policy_budget_view(view: GlobalTagPolicyBudgetView) -> float:
    parsed_row_count = int(view.row_count)
    parsed_sample_rate = float(view.sample_rate)
    parsed_ends_at = int(view.ends_at)
    return float(parsed_row_count) + parsed_sample_rate + float(parsed_ends_at)


def probe_global_tag_policy_budget() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-tag-policy-budget")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_global_tag_policy_budget_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def global_tag_policy_budget_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.14
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def global_tag_policy_budget_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def summarize_default_domain_summaries_for_budget(items: list[DefaultDomainSummary]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_global_tag_policy_budgets_from_summary(items: list[DefaultDomainSummary]) -> list[GlobalTagPolicyBudget]:
    out: list[GlobalTagPolicyBudget] = []
    for item in items:
        derived = new_global_tag_policy_budget(item.code + "-next", item.label())
        out.append(derived)
    return out


def plan_global_tag_policy_budget(item: GlobalTagPolicyBudget) -> str:
    return domain_ledger_bucket(item.net_exposure())


def summarize_fallback_steward_scores_for_budget(items: list[FallbackStewardScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_global_tag_policy_budgets_from_score(items: list[FallbackStewardScore]) -> list[GlobalTagPolicyBudget]:
    out: list[GlobalTagPolicyBudget] = []
    for item in items:
        derived = new_global_tag_policy_budget(item.code + "-next", item.label())
        out.append(derived)
    return out


def apply_global_tag_policy_budget(item: GlobalTagPolicyBudget) -> float:
    return steward_target_weight(5, True)
