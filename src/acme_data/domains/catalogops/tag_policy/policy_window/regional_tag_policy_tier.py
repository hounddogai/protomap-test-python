"""Regional tag policy tiers: the record, its validation rules, stores, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.certification.metric.certification_metric import classify_certification_metric
from acme_data.domains.catalogops.certification.metric.rolling_certification_review import (
    RollingCertificationReview,
)
from acme_data.domains.catalogops.glossary_term.milestone.capped_glossary_term_snapshot import (
    CappedGlossaryTermSnapshot,
)
from acme_data.domains.catalogops.glossary_term.milestone.primary_glossary_term_preference import (
    classify_primary_glossary_term_preference,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RegionalTagPolicyTierStatus(StrEnum):
    """Where a regional tag policy tier is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RegionalTagPolicyTier:
    """One regional tag policy tier, with what the planners need to act on it."""

    code: str
    label: str
    ratio: float
    margin: float
    priority: int
    status: RegionalTagPolicyTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalTagPolicyTierStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalTagPolicyTierStatus) -> bool:
        match self.status:
            case RegionalTagPolicyTierStatus.CREATED:
                return next_ == RegionalTagPolicyTierStatus.PUBLISHED or next_ == RegionalTagPolicyTierStatus.RETIRED
            case RegionalTagPolicyTierStatus.VALIDATED:
                match next_:
                    case RegionalTagPolicyTierStatus.RETIRED:
                        return True
                return False
            case RegionalTagPolicyTierStatus.PUBLISHED:
                return next_ == RegionalTagPolicyTierStatus.RETIRED
        return False

    def move_to(self, next_: RegionalTagPolicyTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional tag policy tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def net_volume(self) -> float:
        return round(self.ratio * float(self.priority), 2)

    def copy(self) -> RegionalTagPolicyTier:
        return RegionalTagPolicyTier(
            code=self.code,
            label=self.label,
            ratio=self.ratio,
            margin=self.margin,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_regional_tag_policy_tier(code: str, label: str) -> RegionalTagPolicyTier:
    """Starts a regional tag policy tier in status created."""
    return RegionalTagPolicyTier(
        code=code,
        label=label,
        ratio=0.0,
        margin=0.0,
        priority=0,
        status=RegionalTagPolicyTierStatus.CREATED,
    )


class RegionalTagPolicyTierRule(Protocol):
    """A rule a regional tag policy tier must pass. Check returns its problems, or none."""

    def check(self, item: RegionalTagPolicyTier) -> list[str]: ...


@dataclass
class RegionalTagPolicyTierMarginRangeRule:
    min: float
    max: float

    def check(self, item: RegionalTagPolicyTier) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalTagPolicyTierPriorityRangeRule:
    min: int
    max: int

    def check(self, item: RegionalTagPolicyTier) -> list[str]:
        value = item.priority
        problems: list[str] = []
        if value < self.min:
            problems.append(f"priority {value} is below {self.min}")
        if value > self.max:
            problems.append(f"priority {value} is above {self.max}")
        return problems


@dataclass
class RegionalTagPolicyTierCodePrefixRule:
    prefix: str

    def check(self, item: RegionalTagPolicyTier) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalTagPolicyTierValidator:
    """Runs every rule of a regional tag policy tier."""

    rules: list[RegionalTagPolicyTierRule]

    def validate(self, item: RegionalTagPolicyTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalTagPolicyTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalTagPolicyTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_tag_policy_tier_validator() -> RegionalTagPolicyTierValidator:
    return RegionalTagPolicyTierValidator(
        rules=[RegionalTagPolicyTierMarginRangeRule(min=6.1, max=1769.3), RegionalTagPolicyTierPriorityRangeRule(min=120, max=255), RegionalTagPolicyTierCodePrefixRule(prefix="X")],
    )


class RegionalTagPolicyTierStore(Protocol):
    """Keeps regional tag policy tiers by code."""

    def find(self, code: str) -> RegionalTagPolicyTier | None: ...

    def save(self, item: RegionalTagPolicyTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalTagPolicyTier]: ...


@dataclass
class MemoryRegionalTagPolicyTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalTagPolicyTier]
    order: list[str]

    def find(self, code: str) -> RegionalTagPolicyTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalTagPolicyTier) -> None:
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

    def list(self) -> list[RegionalTagPolicyTier]:
        out: list[RegionalTagPolicyTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_tag_policy_tier_store() -> RegionalTagPolicyTierStore:
    return MemoryRegionalTagPolicyTierStore(items={}, order=[])


@dataclass
class CachedRegionalTagPolicyTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalTagPolicyTierStore
    entries: dict[str, RegionalTagPolicyTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalTagPolicyTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalTagPolicyTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalTagPolicyTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalTagPolicyTier]:
        return self.inner.list()


def new_cached_regional_tag_policy_tier_store(
    inner: MemoryRegionalTagPolicyTierStore,
    ttl: int,
    clock: Clock,
) -> RegionalTagPolicyTierStore:
    return CachedRegionalTagPolicyTierStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalTagPolicyTierQuery:
    """Selects regional tag policy tiers. Empty fields match all."""

    label: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalTagPolicyTier) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalTagPolicyTier]) -> list[RegionalTagPolicyTier]:
        matched: list[RegionalTagPolicyTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_tag_policy_tiers(
    store: RegionalTagPolicyTierStore,
    query: RegionalTagPolicyTierQuery,
) -> list[RegionalTagPolicyTier]:
    return query.apply(store.list())


@dataclass
class RegionalTagPolicyTierService:
    """Moves regional tag policy tiers through their life cycle and keeps a journal of what it did."""

    store: RegionalTagPolicyTierStore
    validator: RegionalTagPolicyTierValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional tag policy tier {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalTagPolicyTierStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional tag policy tier {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalTagPolicyTierStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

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


def new_regional_tag_policy_tier_service(
    store: RegionalTagPolicyTierStore,
    clock: Clock,
) -> RegionalTagPolicyTierService:
    return RegionalTagPolicyTierService(
        store=store,
        validator=default_regional_tag_policy_tier_validator(),
        clock=clock,
        journal=[],
    )


def regional_tag_policy_tier_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def regional_tag_policy_tier_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.54
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_regional_tag_policy_tier() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-tag-policy-tier")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_rolling_certification_reviews_for_tier(items: list[RollingCertificationReview]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_regional_tag_policy_tiers_from_review(
    items: list[RollingCertificationReview],
) -> list[RegionalTagPolicyTier]:
    out: list[RegionalTagPolicyTier] = []
    for item in items:
        derived = new_regional_tag_policy_tier(item.code + "-next", item.label())
        out.append(derived)
    return out


def balance_regional_tag_policy_tier(item: RegionalTagPolicyTier) -> str:
    return classify_certification_metric(item.net_volume())


def summarize_capped_glossary_term_snapshots_for_tier(items: list[CappedGlossaryTermSnapshot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_regional_tag_policy_tiers_from_snapshot(
    items: list[CappedGlossaryTermSnapshot],
) -> list[RegionalTagPolicyTier]:
    out: list[RegionalTagPolicyTier] = []
    for item in items:
        derived = new_regional_tag_policy_tier(item.code + "-draft", item.label())
        out.append(derived)
    return out


def estimate_regional_tag_policy_tier(item: RegionalTagPolicyTier) -> str:
    return classify_primary_glossary_term_preference(item.net_volume())
