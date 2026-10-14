"""Strict classification milestones: the record, its validation rules, stores, calculation, reports, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.tag_policy.capped_policy_preference.legacy_tag_policy_target import (
    LegacyTagPolicyTarget,
    legacy_tag_policy_target_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictClassificationMilestoneStatus(StrEnum):
    """Where a strict classification milestone is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class StrictClassificationMilestone:
    """One strict classification milestone, with what the planners need to act on it."""

    code: str
    label: str
    external_ref: str
    watermark: int
    sample_rate: float
    status: StrictClassificationMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictClassificationMilestoneStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: StrictClassificationMilestoneStatus) -> bool:
        match self.status:
            case StrictClassificationMilestoneStatus.CREATED:
                match next_:
                    case StrictClassificationMilestoneStatus.VALIDATED | StrictClassificationMilestoneStatus.RETIRED:
                        return True
                return False
            case StrictClassificationMilestoneStatus.VALIDATED:
                match next_:
                    case StrictClassificationMilestoneStatus.PUBLISHED:
                        return True
                return False
            case StrictClassificationMilestoneStatus.PUBLISHED:
                match next_:
                    case StrictClassificationMilestoneStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictClassificationMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict classification milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_value(self) -> float:
        return round(self.sample_rate + float(self.watermark), 2)

    def copy(self) -> StrictClassificationMilestone:
        return StrictClassificationMilestone(
            code=self.code,
            label=self.label,
            external_ref=self.external_ref,
            watermark=self.watermark,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_strict_classification_milestone(code: str, label: str) -> StrictClassificationMilestone:
    """Starts a strict classification milestone in status created."""
    return StrictClassificationMilestone(
        code=code,
        label=label,
        external_ref="",
        watermark=0,
        sample_rate=0.0,
        status=StrictClassificationMilestoneStatus.CREATED,
    )


class StrictClassificationMilestoneRule(Protocol):
    """A rule a strict classification milestone must pass. Check returns its problems, or none."""

    def check(self, item: StrictClassificationMilestone) -> list[str]: ...


@dataclass
class StrictClassificationMilestoneAllowedExternalRefRule:
    allowed: list[str]

    def check(self, item: StrictClassificationMilestone) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.external_ref) in self.allowed:
            return [f"external ref {item.external_ref} is out of range"]
        return []


@dataclass
class StrictClassificationMilestoneWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: StrictClassificationMilestone) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class StrictClassificationMilestoneRequiredExternalRefRule:
    message: str

    def check(self, item: StrictClassificationMilestone) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictClassificationMilestoneValidator:
    """Runs every rule of a strict classification milestone."""

    rules: list[StrictClassificationMilestoneRule]

    def validate(self, item: StrictClassificationMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictClassificationMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictClassificationMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_classification_milestone_validator() -> StrictClassificationMilestoneValidator:
    return StrictClassificationMilestoneValidator(
        rules=[StrictClassificationMilestoneAllowedExternalRefRule(allowed=[]), StrictClassificationMilestoneWatermarkRangeRule(min=16, max=255), StrictClassificationMilestoneRequiredExternalRefRule(message="strict classification milestone needs a value")],
    )


class StrictClassificationMilestoneStore(Protocol):
    """Keeps strict classification milestones by code."""

    def find(self, code: str) -> StrictClassificationMilestone | None: ...

    def save(self, item: StrictClassificationMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictClassificationMilestone]: ...


@dataclass
class MemoryStrictClassificationMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictClassificationMilestone]
    order: list[str]

    def find(self, code: str) -> StrictClassificationMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictClassificationMilestone) -> None:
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

    def list(self) -> list[StrictClassificationMilestone]:
        out: list[StrictClassificationMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_classification_milestone_store() -> StrictClassificationMilestoneStore:
    return MemoryStrictClassificationMilestoneStore(items={}, order=[])


@dataclass
class CachedStrictClassificationMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictClassificationMilestoneStore
    entries: dict[str, StrictClassificationMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictClassificationMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictClassificationMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictClassificationMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictClassificationMilestone]:
        return self.inner.list()


def new_cached_strict_classification_milestone_store(
    inner: MemoryStrictClassificationMilestoneStore,
    ttl: int,
    clock: Clock,
) -> StrictClassificationMilestoneStore:
    return CachedStrictClassificationMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictClassificationMilestoneQuery:
    """Selects strict classification milestones. Empty fields match all."""

    label: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictClassificationMilestone) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictClassificationMilestone]) -> list[StrictClassificationMilestone]:
        matched: list[StrictClassificationMilestone] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_classification_milestones(
    store: StrictClassificationMilestoneStore,
    query: StrictClassificationMilestoneQuery,
) -> list[StrictClassificationMilestone]:
    return query.apply(store.list())


class StrictClassificationMilestoneStep(Protocol):
    """One step of the strict classification milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictClassificationMilestone, value: float) -> float: ...


@dataclass
class LabelStrictClassificationMilestoneAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: StrictClassificationMilestone, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentStrictClassificationMilestoneAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictClassificationMilestone, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapStrictClassificationMilestoneAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictClassificationMilestone, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedStrictClassificationMilestoneAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictClassificationMilestone, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StrictClassificationMilestoneSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: StrictClassificationMilestone, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class MinimumStrictClassificationMilestoneAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictClassificationMilestone, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class StrictClassificationMilestoneEngine:
    """Runs the strict classification milestone steps in order and keeps a trace of each."""

    steps: list[StrictClassificationMilestoneStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: StrictClassificationMilestone) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictClassificationMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_strict_classification_milestone_engine(flags: Registry) -> StrictClassificationMilestoneEngine:
    return StrictClassificationMilestoneEngine(
        steps=[LabelStrictClassificationMilestoneAdjuster(factors={"north": 1.32, "retail": 1.36}), PercentStrictClassificationMilestoneAdjuster(percent=-12.6), CapStrictClassificationMilestoneAdjuster(cap=10906.0), FlaggedStrictClassificationMilestoneAdjuster(flags=flags, flag="strict-classification-milestone-scheduled", percent=2.9), StrictClassificationMilestoneSampleRateOffsetAdjuster(weight=1.12), MinimumStrictClassificationMilestoneAdjuster(minimum=48.7)],
        trace=[],
        floor=4.0,
        ceiling=76987.6,
    )


@dataclass
class StrictClassificationMilestoneReport:
    """Totals of strict classification milestones by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_strict_classification_milestone_report(
    title: str,
    items: list[StrictClassificationMilestone],
    clock: Clock,
) -> StrictClassificationMilestoneReport:
    groups: dict[str, list[StrictClassificationMilestone]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictClassificationMilestone] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_value()), 2)
        counts[key] = len(members)
    return StrictClassificationMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_strict_classification_milestone_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_strict_classification_milestone_code(code: str) -> str:
    """Puts a strict classification milestone code in its canonical SCM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SCM-"):
        return clean
    return f"SCM-{clean.replace(' ', '-')}"


def summarize_legacy_tag_policy_targets_for_milestone(items: list[LegacyTagPolicyTarget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_strict_classification_milestones_from_target(
    items: list[LegacyTagPolicyTarget],
) -> list[StrictClassificationMilestone]:
    out: list[StrictClassificationMilestone] = []
    for item in items:
        derived = new_strict_classification_milestone(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def match_strict_classification_milestone(item: StrictClassificationMilestone) -> float:
    return legacy_tag_policy_target_weight(5, True)
