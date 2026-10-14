"""Manual rule set groups: the record, its validation rules, stores, calculation, views, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.profile.adjustment.manual_profile_adjustment import manual_profile_adjustment_weight
from acme_data.domains.quality.profile.adjustment.tiered_profile_milestone import TieredProfileMilestone
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class ManualRuleSetGroupStatus(StrEnum):
    """Where a manual rule set group is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ManualRuleSetGroup:
    """One manual rule set group, with what the planners need to act on it."""

    code: str
    label: str
    freshness_hours: int
    feature_name: str
    score: float
    revision: int
    null_ratio: float
    status: ManualRuleSetGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualRuleSetGroupStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ManualRuleSetGroupStatus) -> bool:
        match self.status:
            case ManualRuleSetGroupStatus.REQUESTED:
                return next_ == ManualRuleSetGroupStatus.EXPIRED
            case ManualRuleSetGroupStatus.GRANTED:
                return next_ == ManualRuleSetGroupStatus.REVOKED or next_ == ManualRuleSetGroupStatus.EXPIRED
            case ManualRuleSetGroupStatus.REVOKED:
                match next_:
                    case ManualRuleSetGroupStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualRuleSetGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual rule set group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_load(self) -> float:
        return round(float(self.revision) - self.null_ratio, 2)

    def copy(self) -> ManualRuleSetGroup:
        return ManualRuleSetGroup(
            code=self.code,
            label=self.label,
            freshness_hours=self.freshness_hours,
            feature_name=self.feature_name,
            score=self.score,
            revision=self.revision,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_manual_rule_set_group(code: str, label: str) -> ManualRuleSetGroup:
    """Starts a manual rule set group in status requested."""
    return ManualRuleSetGroup(
        code=code,
        label=label,
        freshness_hours=0,
        feature_name="",
        score=0.0,
        revision=0,
        null_ratio=0.0,
        status=ManualRuleSetGroupStatus.REQUESTED,
    )


class ManualRuleSetGroupRule(Protocol):
    """A rule a manual rule set group must pass. Check returns its problems, or none."""

    def check(self, item: ManualRuleSetGroup) -> list[str]: ...


@dataclass
class ManualRuleSetGroupNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: ManualRuleSetGroup) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualRuleSetGroupCodePrefixRule:
    prefix: str

    def check(self, item: ManualRuleSetGroup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualRuleSetGroupFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: ManualRuleSetGroup) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualRuleSetGroupFeatureNameLengthRule:
    max_length: int

    def check(self, item: ManualRuleSetGroup) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualRuleSetGroupValidator:
    """Runs every rule of a manual rule set group."""

    rules: list[ManualRuleSetGroupRule]

    def validate(self, item: ManualRuleSetGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualRuleSetGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualRuleSetGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_rule_set_group_validator() -> ManualRuleSetGroupValidator:
    return ManualRuleSetGroupValidator(
        rules=[ManualRuleSetGroupNullRatioRangeRule(min=4.8, max=3160.4), ManualRuleSetGroupCodePrefixRule(prefix="ACM"), ManualRuleSetGroupFreshnessHoursRangeRule(min=64, max=3600), ManualRuleSetGroupFeatureNameLengthRule(max_length=255)],
    )


class ManualRuleSetGroupStore(Protocol):
    """Keeps manual rule set groups by code."""

    def find(self, code: str) -> ManualRuleSetGroup | None: ...

    def save(self, item: ManualRuleSetGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualRuleSetGroup]: ...


@dataclass
class MemoryManualRuleSetGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualRuleSetGroup]
    order: list[str]

    def find(self, code: str) -> ManualRuleSetGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualRuleSetGroup) -> None:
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

    def list(self) -> list[ManualRuleSetGroup]:
        out: list[ManualRuleSetGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_rule_set_group_store() -> ManualRuleSetGroupStore:
    return MemoryManualRuleSetGroupStore(items={}, order=[])


@dataclass
class CachedManualRuleSetGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualRuleSetGroupStore
    entries: dict[str, ManualRuleSetGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualRuleSetGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualRuleSetGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualRuleSetGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualRuleSetGroup]:
        return self.inner.list()


def new_cached_manual_rule_set_group_store(
    inner: MemoryManualRuleSetGroupStore,
    ttl: int,
    clock: Clock,
) -> ManualRuleSetGroupStore:
    return CachedManualRuleSetGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualRuleSetGroupQuery:
    """Selects manual rule set groups. Empty fields match all."""

    label: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualRuleSetGroup) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualRuleSetGroup]) -> list[ManualRuleSetGroup]:
        matched: list[ManualRuleSetGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_rule_set_groups(
    store: ManualRuleSetGroupStore,
    query: ManualRuleSetGroupQuery,
) -> list[ManualRuleSetGroup]:
    return query.apply(store.list())


class ManualRuleSetGroupFactor(Protocol):
    """One step of the manual rule set group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualRuleSetGroup, value: float) -> float: ...


@dataclass
class ManualRuleSetGroupRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: ManualRuleSetGroup, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class CapManualRuleSetGroupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualRuleSetGroup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedManualRuleSetGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualRuleSetGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelManualRuleSetGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ManualRuleSetGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingManualRuleSetGroupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualRuleSetGroup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredManualRuleSetGroupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualRuleSetGroup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ManualRuleSetGroupEngine:
    """Runs the manual rule set group steps in order and keeps a trace of each."""

    steps: list[ManualRuleSetGroupFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ManualRuleSetGroup) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualRuleSetGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_manual_rule_set_group_engine(flags: Registry) -> ManualRuleSetGroupEngine:
    return ManualRuleSetGroupEngine(
        steps=[ManualRuleSetGroupRevisionOffsetAdjuster(weight=1.41), CapManualRuleSetGroupAdjuster(cap=2776.0), FlaggedManualRuleSetGroupAdjuster(flags=flags, flag="manual-rule-set-group-adaptive", percent=4.7), LabelManualRuleSetGroupAdjuster(factors={"east": 0.95, "north": 1.33, "west": 1.35}), RoundingManualRuleSetGroupAdjuster(step=0.5), TieredManualRuleSetGroupAdjuster(bounds=[743.0, 1666.0, 3378.0], rates=[1.02, 0.81, 0.98])],
        trace=[],
        floor=4.1,
        ceiling=51346.0,
    )


@dataclass
class ManualRuleSetGroupView:
    """How screens and exports show a manual rule set group."""

    code: str
    label_text: str
    freshness_hours: str
    feature_name: str
    score: str
    revision: str
    null_ratio_text: str
    status_label: str


def to_manual_rule_set_group_view(item: ManualRuleSetGroup) -> ManualRuleSetGroupView:
    return ManualRuleSetGroupView(
        code=item.code,
        label_text=truncate(item.label, 40),
        freshness_hours=str(item.freshness_hours),
        feature_name=truncate(item.feature_name, 64),
        score=format(item.score, ".2f"),
        revision=str(item.revision),
        null_ratio_text=format(item.null_ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_manual_rule_set_group_views(items: list[ManualRuleSetGroup]) -> list[ManualRuleSetGroupView]:
    views: list[ManualRuleSetGroupView] = []
    for item in items:
        views.append(to_manual_rule_set_group_view(item))
    return views


def sum_manual_rule_set_group_view(view: ManualRuleSetGroupView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_score = float(view.score)
    parsed_revision = int(view.revision)
    return float(parsed_freshness_hours) + parsed_score + float(parsed_revision)


def merge_manual_rule_set_group_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_manual_rule_set_group(score: float) -> str:
    """Names the band a manual rule set group score falls in."""
    if score < 19.2:
        return "medium"
    if score < 35.0:
        return "minimal"
    if score < 73.5:
        return "low"
    if score < 96.0:
        return "critical"
    return "ok"


def normalize_manual_rule_set_group_code(code: str) -> str:
    """Puts a manual rule set group code in its canonical MRSG- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MRSG-"):
        return clean
    return f"MRSG-{clean.replace(' ', '-')}"


def summarize_tiered_profile_milestones_for_group(items: list[TieredProfileMilestone]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_manual_rule_set_groups_from_milestone(items: list[TieredProfileMilestone]) -> list[ManualRuleSetGroup]:
    out: list[ManualRuleSetGroup] = []
    for item in items:
        derived = new_manual_rule_set_group(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def split_manual_rule_set_group(item: ManualRuleSetGroup) -> float:
    return manual_profile_adjustment_weight(2, True)
