"""Regional expectation overrides: the record, its validation rules, stores, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.profile.adjustment.adaptive_profile_batch import AdaptiveProfileBatch
from acme_data.domains.quality.profile.adjustment.tiered_profile_milestone import tiered_profile_milestone_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RegionalExpectationOverrideStatus(StrEnum):
    """Where a regional expectation override is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RegionalExpectationOverride:
    """The record of a regional expectation override and its current status."""

    code: str
    title: str
    feature_name: str
    region: str
    locale: str
    cost: float
    sample_rate: float
    quantity: int
    tags: list[str]
    limit: int
    summary: str
    status: RegionalExpectationOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalExpectationOverrideStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RegionalExpectationOverrideStatus) -> bool:
        match self.status:
            case RegionalExpectationOverrideStatus.IDLE:
                return next_ == RegionalExpectationOverrideStatus.READY or next_ == RegionalExpectationOverrideStatus.STOPPED
            case RegionalExpectationOverrideStatus.WARMING:
                return next_ == RegionalExpectationOverrideStatus.DRAINING
            case RegionalExpectationOverrideStatus.READY:
                return next_ == RegionalExpectationOverrideStatus.DRAINING or next_ == RegionalExpectationOverrideStatus.STOPPED
            case RegionalExpectationOverrideStatus.DRAINING:
                match next_:
                    case RegionalExpectationOverrideStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalExpectationOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional expectation override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'regional expectation override'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_load(self) -> float:
        return round(float(self.quantity) - self.sample_rate, 2)

    def copy(self) -> RegionalExpectationOverride:
        return RegionalExpectationOverride(
            code=self.code,
            title=self.title,
            feature_name=self.feature_name,
            region=self.region,
            locale=self.locale,
            cost=self.cost,
            sample_rate=self.sample_rate,
            quantity=self.quantity,
            tags=self.tags,
            limit=self.limit,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_regional_expectation_override(code: str, title: str) -> RegionalExpectationOverride:
    """Starts a regional expectation override in status idle."""
    return RegionalExpectationOverride(
        code=code,
        title=title,
        feature_name="",
        region="",
        locale="",
        cost=0.0,
        sample_rate=0.0,
        quantity=0,
        tags=[],
        limit=0,
        summary="",
        status=RegionalExpectationOverrideStatus.IDLE,
    )


class RegionalExpectationOverrideRule(Protocol):
    """A rule a regional expectation override must pass. Check returns its problems, or none."""

    def check(self, item: RegionalExpectationOverride) -> list[str]: ...


@dataclass
class RegionalExpectationOverrideRequiredTitleRule:
    message: str

    def check(self, item: RegionalExpectationOverride) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalExpectationOverrideRequiredFeatureNameRule:
    message: str

    def check(self, item: RegionalExpectationOverride) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalExpectationOverrideTitleLengthRule:
    max_length: int

    def check(self, item: RegionalExpectationOverride) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalExpectationOverrideValidator:
    """Runs every rule of a regional expectation override."""

    rules: list[RegionalExpectationOverrideRule]

    def validate(self, item: RegionalExpectationOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalExpectationOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalExpectationOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_expectation_override_validator() -> RegionalExpectationOverrideValidator:
    return RegionalExpectationOverrideValidator(
        rules=[RegionalExpectationOverrideRequiredTitleRule(message="regional expectation override needs an entry"), RegionalExpectationOverrideRequiredFeatureNameRule(message="regional expectation override needs this field"), RegionalExpectationOverrideTitleLengthRule(max_length=86400)],
    )


class RegionalExpectationOverrideStore(Protocol):
    """Keeps regional expectation overrides by code."""

    def find(self, code: str) -> RegionalExpectationOverride | None: ...

    def save(self, item: RegionalExpectationOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalExpectationOverride]: ...


@dataclass
class MemoryRegionalExpectationOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalExpectationOverride]
    order: list[str]

    def find(self, code: str) -> RegionalExpectationOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalExpectationOverride) -> None:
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

    def list(self) -> list[RegionalExpectationOverride]:
        out: list[RegionalExpectationOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_expectation_override_store() -> RegionalExpectationOverrideStore:
    return MemoryRegionalExpectationOverrideStore(items={}, order=[])


@dataclass
class CachedRegionalExpectationOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalExpectationOverrideStore
    entries: dict[str, RegionalExpectationOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalExpectationOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalExpectationOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalExpectationOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalExpectationOverride]:
        return self.inner.list()


def new_cached_regional_expectation_override_store(
    inner: MemoryRegionalExpectationOverrideStore,
    ttl: int,
    clock: Clock,
) -> RegionalExpectationOverrideStore:
    return CachedRegionalExpectationOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalExpectationOverrideQuery:
    """Selects regional expectation overrides. Empty fields match all."""

    region: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalExpectationOverride) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalExpectationOverride]) -> list[RegionalExpectationOverride]:
        matched: list[RegionalExpectationOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_expectation_overrides(
    store: RegionalExpectationOverrideStore,
    query: RegionalExpectationOverrideQuery,
) -> list[RegionalExpectationOverride]:
    return query.apply(store.list())


@dataclass
class RegionalExpectationOverrideView:
    """How screens and exports show a regional expectation override."""

    code: str
    title_text: str
    feature_name: str
    region: str
    locale_text: str
    cost_text: str
    sample_rate_text: str
    quantity: str
    limit: str
    summary_text: str
    status_label: str


def to_regional_expectation_override_view(item: RegionalExpectationOverride) -> RegionalExpectationOverrideView:
    return RegionalExpectationOverrideView(
        code=item.code,
        title_text=item.title,
        feature_name=truncate(item.feature_name, 120),
        region=item.region,
        locale_text=item.locale,
        cost_text=format(item.cost, ".2f"),
        sample_rate_text=format(item.sample_rate, ".2f"),
        quantity=str(item.quantity),
        limit=str(item.limit),
        summary_text=item.summary,
        status_label=f"{item.status}".upper(),
    )


def to_regional_expectation_override_views(
    items: list[RegionalExpectationOverride],
) -> list[RegionalExpectationOverrideView]:
    views: list[RegionalExpectationOverrideView] = []
    for item in items:
        views.append(to_regional_expectation_override_view(item))
    return views


def sum_regional_expectation_override_view(view: RegionalExpectationOverrideView) -> float:
    parsed_cost = float(view.cost_text)
    parsed_sample_rate = float(view.sample_rate_text)
    parsed_quantity = int(view.quantity)
    return parsed_cost + parsed_sample_rate + float(parsed_quantity)


def normalize_regional_expectation_override_code(code: str) -> str:
    """Puts a regional expectation override code in its canonical REO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("REO-"):
        return clean
    return f"REO-{clean.replace(' ', '-')}"


def probe_regional_expectation_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-expectation-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_regional_expectation_override_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_regional_expectation_override(score: float) -> str:
    """Names the band a regional expectation override score falls in."""
    if score < 13.8:
        return "ok"
    if score < 58.6:
        return "critical"
    if score < 69.9:
        return "high"
    if score < 90.6:
        return "minimal"
    return "low"


def summarize_adaptive_profile_batches_for_override(items: list[AdaptiveProfileBatch]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_regional_expectation_overrides_from_batch(
    items: list[AdaptiveProfileBatch],
) -> list[RegionalExpectationOverride]:
    out: list[RegionalExpectationOverride] = []
    for item in items:
        derived = new_regional_expectation_override(item.code + "-draft", item.label())
        out.append(derived)
    return out


def allocate_regional_expectation_override(item: RegionalExpectationOverride) -> str:
    return tiered_profile_milestone_bucket(item.effective_load())
