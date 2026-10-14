"""Rule set preferences: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.profile.slot.regional_profile_rollup import (
    RegionalProfileRollup,
    classify_regional_profile_rollup,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class RuleSetPreferenceStatus(StrEnum):
    """Where a rule set preference is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RuleSetPreference:
    """The record of a rule set preference and its current status."""

    code: str
    title: str
    locale: str
    freshness_hours: int
    attributes: dict[str, str]
    currency: str
    status: RuleSetPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RuleSetPreferenceStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RuleSetPreferenceStatus) -> bool:
        match self.status:
            case RuleSetPreferenceStatus.OPEN:
                return next_ == RuleSetPreferenceStatus.RESOLVED
            case RuleSetPreferenceStatus.IN_REVIEW:
                return next_ == RuleSetPreferenceStatus.REOPENED
            case RuleSetPreferenceStatus.RESOLVED:
                return next_ == RuleSetPreferenceStatus.REOPENED
            case RuleSetPreferenceStatus.REOPENED:
                return next_ == RuleSetPreferenceStatus.ARCHIVED
        return False

    def move_to(self, next_: RuleSetPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rule set preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'rule set preference'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.freshness_hours)

    def copy(self) -> RuleSetPreference:
        return RuleSetPreference(
            code=self.code,
            title=self.title,
            locale=self.locale,
            freshness_hours=self.freshness_hours,
            attributes=self.attributes,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_rule_set_preference(code: str, title: str) -> RuleSetPreference:
    """Starts a rule set preference in status open."""
    return RuleSetPreference(
        code=code,
        title=title,
        locale="",
        freshness_hours=0,
        attributes={},
        currency="",
        status=RuleSetPreferenceStatus.OPEN,
    )


class RuleSetPreferenceRule(Protocol):
    """A rule a rule set preference must pass. Check returns its problems, or none."""

    def check(self, item: RuleSetPreference) -> list[str]: ...


@dataclass
class RuleSetPreferenceCodePrefixRule:
    prefix: str

    def check(self, item: RuleSetPreference) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RuleSetPreferenceTitleLengthRule:
    max_length: int

    def check(self, item: RuleSetPreference) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RuleSetPreferenceAllowedTitleRule:
    allowed: list[str]

    def check(self, item: RuleSetPreference) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is above maximum"]
        return []


@dataclass
class RuleSetPreferenceValidator:
    """Runs every rule of a rule set preference."""

    rules: list[RuleSetPreferenceRule]

    def validate(self, item: RuleSetPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RuleSetPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RuleSetPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rule_set_preference_validator() -> RuleSetPreferenceValidator:
    return RuleSetPreferenceValidator(
        rules=[RuleSetPreferenceCodePrefixRule(prefix="ACM"), RuleSetPreferenceTitleLengthRule(max_length=80), RuleSetPreferenceAllowedTitleRule(allowed=["legacy", "adaptive"])],
    )


class RuleSetPreferenceStore(Protocol):
    """Keeps rule set preferences by code."""

    def find(self, code: str) -> RuleSetPreference | None: ...

    def save(self, item: RuleSetPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RuleSetPreference]: ...


@dataclass
class MemoryRuleSetPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RuleSetPreference]
    order: list[str]

    def find(self, code: str) -> RuleSetPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RuleSetPreference) -> None:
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

    def list(self) -> list[RuleSetPreference]:
        out: list[RuleSetPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rule_set_preference_store() -> RuleSetPreferenceStore:
    return MemoryRuleSetPreferenceStore(items={}, order=[])


@dataclass
class CachedRuleSetPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRuleSetPreferenceStore
    entries: dict[str, RuleSetPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RuleSetPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RuleSetPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RuleSetPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RuleSetPreference]:
        return self.inner.list()


def new_cached_rule_set_preference_store(
    inner: MemoryRuleSetPreferenceStore,
    ttl: int,
    clock: Clock,
) -> RuleSetPreferenceStore:
    return CachedRuleSetPreferenceStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RuleSetPreferenceQuery:
    """Selects rule set preferences. Empty fields match all."""

    locale: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: RuleSetPreference) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RuleSetPreference]) -> list[RuleSetPreference]:
        matched: list[RuleSetPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rule_set_preferences(
    store: RuleSetPreferenceStore,
    query: RuleSetPreferenceQuery,
) -> list[RuleSetPreference]:
    return query.apply(store.list())


class RuleSetPreferenceStep(Protocol):
    """One step of the rule set preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RuleSetPreference, value: float) -> float: ...


@dataclass
class CapRuleSetPreferenceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RuleSetPreference, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedRuleSetPreferenceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RuleSetPreference, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentRuleSetPreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RuleSetPreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RuleSetPreferenceFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: RuleSetPreference, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class TieredRuleSetPreferenceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RuleSetPreference, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumRuleSetPreferenceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RuleSetPreference, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RuleSetPreferenceEngine:
    """Runs the rule set preference steps in order and keeps a trace of each."""

    steps: list[RuleSetPreferenceStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RuleSetPreference) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RuleSetPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_rule_set_preference_engine(flags: Registry) -> RuleSetPreferenceEngine:
    return RuleSetPreferenceEngine(
        steps=[CapRuleSetPreferenceAdjuster(cap=31757.0), FlaggedRuleSetPreferenceAdjuster(flags=flags, flag="rule-set-preference-manual", percent=7.8), PercentRuleSetPreferenceAdjuster(percent=-1.2), RuleSetPreferenceFreshnessHoursOffsetAdjuster(weight=1.16), TieredRuleSetPreferenceAdjuster(bounds=[1785.0, 4614.0, 8439.0, 9147.0], rates=[0.82, 1.06, 1.15, 1.06]), MinimumRuleSetPreferenceAdjuster(minimum=29.6)],
        trace=[],
        floor=3.6,
        ceiling=17766.0,
    )


@dataclass
class RuleSetPreferenceView:
    """How screens and exports show a rule set preference."""

    code_text: str
    title_text: str
    locale_text: str
    freshness_hours: str
    currency: str
    status_label: str


def to_rule_set_preference_view(item: RuleSetPreference) -> RuleSetPreferenceView:
    return RuleSetPreferenceView(
        code_text=item.code,
        title_text=item.title,
        locale_text=truncate(item.locale, 64),
        freshness_hours=str(item.freshness_hours),
        currency=item.currency,
        status_label=f"{item.status}".upper(),
    )


def to_rule_set_preference_views(items: list[RuleSetPreference]) -> list[RuleSetPreferenceView]:
    views: list[RuleSetPreferenceView] = []
    for item in items:
        views.append(to_rule_set_preference_view(item))
    return views


def sum_rule_set_preference_view(view: RuleSetPreferenceView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    return float(parsed_freshness_hours)


@dataclass
class RuleSetPreferenceDesk:
    """Moves rule set preferences through their life cycle and keeps a journal of what it did."""

    store: RuleSetPreferenceStore
    validator: RuleSetPreferenceValidator
    clock: Clock
    journal: list[str]
    engine: RuleSetPreferenceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rule set preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(RuleSetPreferenceStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rule set preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RuleSetPreferenceStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rule set preference {code} not found")
        result = self.engine.evaluate(item)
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


def new_rule_set_preference_desk(
    store: RuleSetPreferenceStore,
    clock: Clock,
    flags: Registry,
) -> RuleSetPreferenceDesk:
    return RuleSetPreferenceDesk(
        store=store,
        validator=default_rule_set_preference_validator(),
        clock=clock,
        journal=[],
        engine=default_rule_set_preference_engine(flags),
    )


def rule_set_preference_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def normalize_rule_set_preference_code(code: str) -> str:
    """Puts a rule set preference code in its canonical RSP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RSP-"):
        return clean
    return f"RSP-{clean.replace(' ', '-')}"


def summarize_regional_profile_rollups_for_preference(items: list[RegionalProfileRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_rule_set_preferences_from_rollup(items: list[RegionalProfileRollup]) -> list[RuleSetPreference]:
    out: list[RuleSetPreference] = []
    for item in items:
        derived = new_rule_set_preference(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def assign_rule_set_preference(item: RuleSetPreference) -> str:
    return classify_regional_profile_rollup(item.measured_value())
