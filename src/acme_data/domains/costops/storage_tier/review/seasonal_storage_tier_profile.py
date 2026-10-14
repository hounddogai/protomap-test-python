"""Seasonal storage tier profiles: the record, its validation rules, stores, calculation, views, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.warehouse_credit.credit_audit.rolling_warehouse_credit_audit import (
    RollingWarehouseCreditAudit,
    normalize_rolling_warehouse_credit_audit_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class SeasonalStorageTierProfileStatus(StrEnum):
    """Where a seasonal storage tier profile is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class SeasonalStorageTierProfile:
    """One seasonal storage tier profile, with what the planners need to act on it."""

    code: str
    label: str
    freshness_hours: int
    rate: float
    external_ref: str
    score: float
    grace_days: int
    feature_name: str
    threshold: float
    contact_email: str
    tags: list[str]
    status: SeasonalStorageTierProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalStorageTierProfileStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: SeasonalStorageTierProfileStatus) -> bool:
        match self.status:
            case SeasonalStorageTierProfileStatus.CREATED:
                return next_ == SeasonalStorageTierProfileStatus.PUBLISHED or next_ == SeasonalStorageTierProfileStatus.RETIRED
            case SeasonalStorageTierProfileStatus.VALIDATED:
                return next_ == SeasonalStorageTierProfileStatus.PUBLISHED or next_ == SeasonalStorageTierProfileStatus.RETIRED
            case SeasonalStorageTierProfileStatus.PUBLISHED:
                match next_:
                    case SeasonalStorageTierProfileStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalStorageTierProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal storage tier profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_load(self) -> float:
        return round(self.threshold + float(self.grace_days), 2)

    def copy(self) -> SeasonalStorageTierProfile:
        return SeasonalStorageTierProfile(
            code=self.code,
            label=self.label,
            freshness_hours=self.freshness_hours,
            rate=self.rate,
            external_ref=self.external_ref,
            score=self.score,
            grace_days=self.grace_days,
            feature_name=self.feature_name,
            threshold=self.threshold,
            contact_email=self.contact_email,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_seasonal_storage_tier_profile(code: str, label: str) -> SeasonalStorageTierProfile:
    """Starts a seasonal storage tier profile in status created."""
    return SeasonalStorageTierProfile(
        code=code,
        label=label,
        freshness_hours=0,
        rate=0.0,
        external_ref="",
        score=0.0,
        grace_days=0,
        feature_name="",
        threshold=0.0,
        contact_email="",
        tags=[],
        status=SeasonalStorageTierProfileStatus.CREATED,
    )


class SeasonalStorageTierProfileRule(Protocol):
    """A rule a seasonal storage tier profile must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalStorageTierProfile) -> list[str]: ...


@dataclass
class SeasonalStorageTierProfileCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalStorageTierProfile) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalStorageTierProfileRequiredExternalRefRule:
    message: str

    def check(self, item: SeasonalStorageTierProfile) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalStorageTierProfileTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: SeasonalStorageTierProfile) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class SeasonalStorageTierProfileLabelLengthRule:
    max_length: int

    def check(self, item: SeasonalStorageTierProfile) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalStorageTierProfileRequiredFeatureNameRule:
    message: str

    def check(self, item: SeasonalStorageTierProfile) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalStorageTierProfileExternalRefLengthRule:
    max_length: int

    def check(self, item: SeasonalStorageTierProfile) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalStorageTierProfileValidator:
    """Runs every rule of a seasonal storage tier profile."""

    rules: list[SeasonalStorageTierProfileRule]

    def validate(self, item: SeasonalStorageTierProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalStorageTierProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalStorageTierProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_storage_tier_profile_validator() -> SeasonalStorageTierProfileValidator:
    return SeasonalStorageTierProfileValidator(
        rules=[SeasonalStorageTierProfileCodeLengthRule(max_length=64), SeasonalStorageTierProfileRequiredExternalRefRule(message="seasonal storage tier profile needs an entry"), SeasonalStorageTierProfileTagsLimitRule(max_count=80, banned=["default"]), SeasonalStorageTierProfileLabelLengthRule(max_length=86400), SeasonalStorageTierProfileRequiredFeatureNameRule(message="seasonal storage tier profile needs this field"), SeasonalStorageTierProfileExternalRefLengthRule(max_length=120)],
    )


class SeasonalStorageTierProfileStore(Protocol):
    """Keeps seasonal storage tier profiles by code."""

    def find(self, code: str) -> SeasonalStorageTierProfile | None: ...

    def save(self, item: SeasonalStorageTierProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalStorageTierProfile]: ...


@dataclass
class MemorySeasonalStorageTierProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalStorageTierProfile]
    order: list[str]

    def find(self, code: str) -> SeasonalStorageTierProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalStorageTierProfile) -> None:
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

    def list(self) -> list[SeasonalStorageTierProfile]:
        out: list[SeasonalStorageTierProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_storage_tier_profile_store() -> SeasonalStorageTierProfileStore:
    return MemorySeasonalStorageTierProfileStore(items={}, order=[])


@dataclass
class CachedSeasonalStorageTierProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalStorageTierProfileStore
    entries: dict[str, SeasonalStorageTierProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalStorageTierProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalStorageTierProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalStorageTierProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalStorageTierProfile]:
        return self.inner.list()


def new_cached_seasonal_storage_tier_profile_store(
    inner: MemorySeasonalStorageTierProfileStore,
    ttl: int,
    clock: Clock,
) -> SeasonalStorageTierProfileStore:
    return CachedSeasonalStorageTierProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalStorageTierProfileQuery:
    """Selects seasonal storage tier profiles. Empty fields match all."""

    label: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalStorageTierProfile) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalStorageTierProfile]) -> list[SeasonalStorageTierProfile]:
        matched: list[SeasonalStorageTierProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_storage_tier_profiles(
    store: SeasonalStorageTierProfileStore,
    query: SeasonalStorageTierProfileQuery,
) -> list[SeasonalStorageTierProfile]:
    return query.apply(store.list())


class SeasonalStorageTierProfileAdjuster(Protocol):
    """One step of the seasonal storage tier profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalStorageTierProfile, value: float) -> float: ...


@dataclass
class CapSeasonalStorageTierProfileAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalStorageTierProfile, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedSeasonalStorageTierProfileAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalStorageTierProfile, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumSeasonalStorageTierProfileAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalStorageTierProfile, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredSeasonalStorageTierProfileAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalStorageTierProfile, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LabelSeasonalStorageTierProfileAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: SeasonalStorageTierProfile, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class SeasonalStorageTierProfileScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: SeasonalStorageTierProfile, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class SeasonalStorageTierProfileEngine:
    """Runs the seasonal storage tier profile steps in order and keeps a trace of each."""

    steps: list[SeasonalStorageTierProfileAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SeasonalStorageTierProfile) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[SeasonalStorageTierProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_seasonal_storage_tier_profile_engine(flags: Registry) -> SeasonalStorageTierProfileEngine:
    return SeasonalStorageTierProfileEngine(
        steps=[CapSeasonalStorageTierProfileAdjuster(cap=22092.0), FlaggedSeasonalStorageTierProfileAdjuster(flags=flags, flag="seasonal-storage-tier-profile-pending", percent=3.3), MinimumSeasonalStorageTierProfileAdjuster(minimum=17.0), TieredSeasonalStorageTierProfileAdjuster(bounds=[2656.0, 3150.0, 7059.0, 8232.0], rates=[1.19, 0.84, 0.93, 0.99]), LabelSeasonalStorageTierProfileAdjuster(factors={"central": 1.0, "north": 1.24}), SeasonalStorageTierProfileScoreOffsetAdjuster(weight=0.5)],
        trace=[],
        floor=0.6,
        ceiling=10504.3,
    )


@dataclass
class SeasonalStorageTierProfileView:
    """How screens and exports show a seasonal storage tier profile."""

    code_text: str
    label_text: str
    freshness_hours: str
    rate_text: str
    external_ref: str
    score: str
    grace_days: str
    feature_name_text: str
    threshold_text: str
    contact_email: str
    status_label: str


def to_seasonal_storage_tier_profile_view(item: SeasonalStorageTierProfile) -> SeasonalStorageTierProfileView:
    return SeasonalStorageTierProfileView(
        code_text=item.code,
        label_text=truncate(item.label, 120),
        freshness_hours=str(item.freshness_hours),
        rate_text=format(item.rate, ".2f"),
        external_ref=item.external_ref,
        score=format(item.score, ".2f"),
        grace_days=str(item.grace_days),
        feature_name_text=item.feature_name,
        threshold_text=format(item.threshold, ".2f"),
        contact_email=item.contact_email,
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_storage_tier_profile_views(
    items: list[SeasonalStorageTierProfile],
) -> list[SeasonalStorageTierProfileView]:
    views: list[SeasonalStorageTierProfileView] = []
    for item in items:
        views.append(to_seasonal_storage_tier_profile_view(item))
    return views


def sum_seasonal_storage_tier_profile_view(view: SeasonalStorageTierProfileView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_rate = float(view.rate_text)
    parsed_score = float(view.score)
    return float(parsed_freshness_hours) + parsed_rate + parsed_score


def normalize_seasonal_storage_tier_profile_code(code: str) -> str:
    """Puts a seasonal storage tier profile code in its canonical SSTP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SSTP-"):
        return clean
    return f"SSTP-{clean.replace(' ', '-')}"


def seasonal_storage_tier_profile_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_rolling_warehouse_credit_audits_for_profile(
    items: list[RollingWarehouseCreditAudit],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_seasonal_storage_tier_profiles_from_audit(
    items: list[RollingWarehouseCreditAudit],
) -> list[SeasonalStorageTierProfile]:
    out: list[SeasonalStorageTierProfile] = []
    for item in items:
        derived = new_seasonal_storage_tier_profile(item.code + "-draft", item.label())
        out.append(derived)
    return out


def estimate_seasonal_storage_tier_profile(item: SeasonalStorageTierProfile) -> str:
    return normalize_rolling_warehouse_credit_audit_code(item.code)
