"""Legacy purpose profiles: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.masking_rule.allocation.rolling_masking_rule_ledger import (
    normalize_rolling_masking_rule_ledger_code,
)
from acme_data.domains.governance.masking_rule.allocation.seasonal_masking_rule_allocation import (
    SeasonalMaskingRuleAllocation,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LegacyPurposeProfileStatus(StrEnum):
    """Where a legacy purpose profile is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LegacyPurposeProfile:
    """A legacy purpose profile as the purpose team keeps it."""

    code: str
    title: str
    freshness_hours: int
    priority: int
    feature_name: str
    description: str
    notes: str
    weight: float
    status: LegacyPurposeProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyPurposeProfileStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyPurposeProfileStatus) -> bool:
        match self.status:
            case LegacyPurposeProfileStatus.CREATED:
                return next_ == LegacyPurposeProfileStatus.VALIDATED or next_ == LegacyPurposeProfileStatus.RETIRED
            case LegacyPurposeProfileStatus.VALIDATED:
                match next_:
                    case LegacyPurposeProfileStatus.PUBLISHED | LegacyPurposeProfileStatus.RETIRED:
                        return True
                return False
            case LegacyPurposeProfileStatus.PUBLISHED:
                return next_ == LegacyPurposeProfileStatus.RETIRED
        return False

    def move_to(self, next_: LegacyPurposeProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy purpose profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'legacy purpose profile'} {self.code}"

    def effective_volume(self) -> float:
        return round(float(self.freshness_hours) - float(self.priority), 2)

    def copy(self) -> LegacyPurposeProfile:
        return LegacyPurposeProfile(
            code=self.code,
            title=self.title,
            freshness_hours=self.freshness_hours,
            priority=self.priority,
            feature_name=self.feature_name,
            description=self.description,
            notes=self.notes,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_legacy_purpose_profile(code: str, title: str) -> LegacyPurposeProfile:
    """Starts a legacy purpose profile in status created."""
    return LegacyPurposeProfile(
        code=code,
        title=title,
        freshness_hours=0,
        priority=0,
        feature_name="",
        description="",
        notes="",
        weight=0.0,
        status=LegacyPurposeProfileStatus.CREATED,
    )


class LegacyPurposeProfileRule(Protocol):
    """A rule a legacy purpose profile must pass. Check returns its problems, or none."""

    def check(self, item: LegacyPurposeProfile) -> list[str]: ...


@dataclass
class LegacyPurposeProfileCodeLengthRule:
    max_length: int

    def check(self, item: LegacyPurposeProfile) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyPurposeProfileDescriptionLengthRule:
    max_length: int

    def check(self, item: LegacyPurposeProfile) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyPurposeProfileWeightRangeRule:
    min: float
    max: float

    def check(self, item: LegacyPurposeProfile) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyPurposeProfileCodePrefixRule:
    prefix: str

    def check(self, item: LegacyPurposeProfile) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyPurposeProfileAllowedDescriptionRule:
    allowed: list[str]

    def check(self, item: LegacyPurposeProfile) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.description) in self.allowed:
            return [f"description {item.description} is too long"]
        return []


@dataclass
class LegacyPurposeProfileFeatureNameLengthRule:
    max_length: int

    def check(self, item: LegacyPurposeProfile) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyPurposeProfileValidator:
    """Runs every rule of a legacy purpose profile."""

    rules: list[LegacyPurposeProfileRule]

    def validate(self, item: LegacyPurposeProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyPurposeProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyPurposeProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_purpose_profile_validator() -> LegacyPurposeProfileValidator:
    return LegacyPurposeProfileValidator(
        rules=[LegacyPurposeProfileCodeLengthRule(max_length=64), LegacyPurposeProfileDescriptionLengthRule(max_length=32), LegacyPurposeProfileWeightRangeRule(min=7.2, max=1836.6), LegacyPurposeProfileCodePrefixRule(prefix="X"), LegacyPurposeProfileAllowedDescriptionRule(allowed=["capped", "scheduled"]), LegacyPurposeProfileFeatureNameLengthRule(max_length=32)],
    )


class LegacyPurposeProfileStore(Protocol):
    """Keeps legacy purpose profiles by code."""

    def find(self, code: str) -> LegacyPurposeProfile | None: ...

    def save(self, item: LegacyPurposeProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyPurposeProfile]: ...


@dataclass
class MemoryLegacyPurposeProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyPurposeProfile]
    order: list[str]

    def find(self, code: str) -> LegacyPurposeProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyPurposeProfile) -> None:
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

    def list(self) -> list[LegacyPurposeProfile]:
        out: list[LegacyPurposeProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_purpose_profile_store() -> LegacyPurposeProfileStore:
    return MemoryLegacyPurposeProfileStore(items={}, order=[])


@dataclass
class CachedLegacyPurposeProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyPurposeProfileStore
    entries: dict[str, LegacyPurposeProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyPurposeProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyPurposeProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyPurposeProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyPurposeProfile]:
        return self.inner.list()


def new_cached_legacy_purpose_profile_store(
    inner: MemoryLegacyPurposeProfileStore,
    ttl: int,
    clock: Clock,
) -> LegacyPurposeProfileStore:
    return CachedLegacyPurposeProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyPurposeProfileQuery:
    """Selects legacy purpose profiles. Empty fields match all."""

    title: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyPurposeProfile) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyPurposeProfile]) -> list[LegacyPurposeProfile]:
        matched: list[LegacyPurposeProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_purpose_profiles(
    store: LegacyPurposeProfileStore,
    query: LegacyPurposeProfileQuery,
) -> list[LegacyPurposeProfile]:
    return query.apply(store.list())


class LegacyPurposeProfileStep(Protocol):
    """One step of the legacy purpose profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyPurposeProfile, value: float) -> float: ...


@dataclass
class PercentLegacyPurposeProfileAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyPurposeProfile, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedLegacyPurposeProfileAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyPurposeProfile, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LegacyPurposeProfileWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: LegacyPurposeProfile, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class TieredLegacyPurposeProfileAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyPurposeProfile, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapLegacyPurposeProfileAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyPurposeProfile, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LegacyPurposeProfileEngine:
    """Runs the legacy purpose profile steps in order and keeps a trace of each."""

    steps: list[LegacyPurposeProfileStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LegacyPurposeProfile) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[LegacyPurposeProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_legacy_purpose_profile_engine(flags: Registry) -> LegacyPurposeProfileEngine:
    return LegacyPurposeProfileEngine(
        steps=[PercentLegacyPurposeProfileAdjuster(percent=-21.6), FlaggedLegacyPurposeProfileAdjuster(flags=flags, flag="legacy-purpose-profile-global", percent=7.5), LegacyPurposeProfileWeightOffsetAdjuster(weight=1.95), TieredLegacyPurposeProfileAdjuster(bounds=[3657.0, 7259.0], rates=[0.9, 0.83]), CapLegacyPurposeProfileAdjuster(cap=31624.0)],
        trace=[],
        floor=0.2,
        ceiling=88842.2,
    )


@dataclass
class LegacyPurposeProfileManager:
    """Moves legacy purpose profiles through their life cycle and keeps a journal of what it did."""

    store: LegacyPurposeProfileStore
    validator: LegacyPurposeProfileValidator
    clock: Clock
    journal: list[str]
    engine: LegacyPurposeProfileEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy purpose profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyPurposeProfileStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy purpose profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyPurposeProfileStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy purpose profile {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_legacy_purpose_profile_manager(
    store: LegacyPurposeProfileStore,
    clock: Clock,
    flags: Registry,
) -> LegacyPurposeProfileManager:
    return LegacyPurposeProfileManager(
        store=store,
        validator=default_legacy_purpose_profile_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_purpose_profile_engine(flags),
    )


def legacy_purpose_profile_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def probe_legacy_purpose_profile() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-purpose-profile")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def legacy_purpose_profile_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 37514.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 37514.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_seasonal_masking_rule_allocations_for_profile(
    items: list[SeasonalMaskingRuleAllocation],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_legacy_purpose_profiles_from_allocation(
    items: list[SeasonalMaskingRuleAllocation],
) -> list[LegacyPurposeProfile]:
    out: list[LegacyPurposeProfile] = []
    for item in items:
        derived = new_legacy_purpose_profile(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def reconcile_legacy_purpose_profile(item: LegacyPurposeProfile) -> str:
    return normalize_rolling_masking_rule_ledger_code(item.code)
