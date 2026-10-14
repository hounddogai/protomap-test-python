"""Legacy masking rule rollups: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.purpose.window.adaptive_purpose_policy import (
    AdaptivePurposePolicy,
    adaptive_purpose_policy_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LegacyMaskingRuleRollupStatus(StrEnum):
    """Where a legacy masking rule rollup is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LegacyMaskingRuleRollup:
    """The record of a legacy masking rule rollup and its current status."""

    code: str
    title: str
    retries: int
    updated_at: int
    accuracy: float
    revision: int
    partition: str
    pinned: bool
    locale: str
    dataset_id: str
    window_days: int
    status: LegacyMaskingRuleRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyMaskingRuleRollupStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyMaskingRuleRollupStatus) -> bool:
        match self.status:
            case LegacyMaskingRuleRollupStatus.CREATED:
                return next_ == LegacyMaskingRuleRollupStatus.PUBLISHED or next_ == LegacyMaskingRuleRollupStatus.RETIRED
            case LegacyMaskingRuleRollupStatus.VALIDATED:
                match next_:
                    case LegacyMaskingRuleRollupStatus.PUBLISHED | LegacyMaskingRuleRollupStatus.RETIRED:
                        return True
                return False
            case LegacyMaskingRuleRollupStatus.PUBLISHED:
                match next_:
                    case LegacyMaskingRuleRollupStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyMaskingRuleRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy masking rule rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_exposure(self) -> float:
        return round(float(self.revision) * float(self.retries), 2)

    def copy(self) -> LegacyMaskingRuleRollup:
        return LegacyMaskingRuleRollup(
            code=self.code,
            title=self.title,
            retries=self.retries,
            updated_at=self.updated_at,
            accuracy=self.accuracy,
            revision=self.revision,
            partition=self.partition,
            pinned=self.pinned,
            locale=self.locale,
            dataset_id=self.dataset_id,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_legacy_masking_rule_rollup(code: str, title: str) -> LegacyMaskingRuleRollup:
    """Starts a legacy masking rule rollup in status created."""
    return LegacyMaskingRuleRollup(
        code=code,
        title=title,
        retries=0,
        updated_at=0,
        accuracy=0.0,
        revision=0,
        partition="",
        pinned=False,
        locale="",
        dataset_id="",
        window_days=0,
        status=LegacyMaskingRuleRollupStatus.CREATED,
    )


class LegacyMaskingRuleRollupRule(Protocol):
    """A rule a legacy masking rule rollup must pass. Check returns its problems, or none."""

    def check(self, item: LegacyMaskingRuleRollup) -> list[str]: ...


@dataclass
class LegacyMaskingRuleRollupCodeLengthRule:
    max_length: int

    def check(self, item: LegacyMaskingRuleRollup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyMaskingRuleRollupRequiredPartitionRule:
    message: str

    def check(self, item: LegacyMaskingRuleRollup) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyMaskingRuleRollupUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: LegacyMaskingRuleRollup) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class LegacyMaskingRuleRollupLocaleLengthRule:
    max_length: int

    def check(self, item: LegacyMaskingRuleRollup) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyMaskingRuleRollupCodePrefixRule:
    prefix: str

    def check(self, item: LegacyMaskingRuleRollup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyMaskingRuleRollupAllowedTitleRule:
    allowed: list[str]

    def check(self, item: LegacyMaskingRuleRollup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is not allowed"]
        return []


@dataclass
class LegacyMaskingRuleRollupValidator:
    """Runs every rule of a legacy masking rule rollup."""

    rules: list[LegacyMaskingRuleRollupRule]

    def validate(self, item: LegacyMaskingRuleRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyMaskingRuleRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyMaskingRuleRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_masking_rule_rollup_validator() -> LegacyMaskingRuleRollupValidator:
    return LegacyMaskingRuleRollupValidator(
        rules=[LegacyMaskingRuleRollupCodeLengthRule(max_length=120), LegacyMaskingRuleRollupRequiredPartitionRule(message="legacy masking rule rollup needs an entry"), LegacyMaskingRuleRollupUpdatedAtRangeRule(min=80, max=1000), LegacyMaskingRuleRollupLocaleLengthRule(max_length=255), LegacyMaskingRuleRollupCodePrefixRule(prefix="X"), LegacyMaskingRuleRollupAllowedTitleRule(allowed=["seasonal", "manual", "seasonal"])],
    )


class LegacyMaskingRuleRollupStore(Protocol):
    """Keeps legacy masking rule rollups by code."""

    def find(self, code: str) -> LegacyMaskingRuleRollup | None: ...

    def save(self, item: LegacyMaskingRuleRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyMaskingRuleRollup]: ...


@dataclass
class MemoryLegacyMaskingRuleRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyMaskingRuleRollup]
    order: list[str]

    def find(self, code: str) -> LegacyMaskingRuleRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyMaskingRuleRollup) -> None:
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

    def list(self) -> list[LegacyMaskingRuleRollup]:
        out: list[LegacyMaskingRuleRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_masking_rule_rollup_store() -> LegacyMaskingRuleRollupStore:
    return MemoryLegacyMaskingRuleRollupStore(items={}, order=[])


@dataclass
class CachedLegacyMaskingRuleRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyMaskingRuleRollupStore
    entries: dict[str, LegacyMaskingRuleRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyMaskingRuleRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyMaskingRuleRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyMaskingRuleRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyMaskingRuleRollup]:
        return self.inner.list()


def new_cached_legacy_masking_rule_rollup_store(
    inner: MemoryLegacyMaskingRuleRollupStore,
    ttl: int,
    clock: Clock,
) -> LegacyMaskingRuleRollupStore:
    return CachedLegacyMaskingRuleRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyMaskingRuleRollupQuery:
    """Selects legacy masking rule rollups. Empty fields match all."""

    locale: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyMaskingRuleRollup) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyMaskingRuleRollup]) -> list[LegacyMaskingRuleRollup]:
        matched: list[LegacyMaskingRuleRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_masking_rule_rollups(
    store: LegacyMaskingRuleRollupStore,
    query: LegacyMaskingRuleRollupQuery,
) -> list[LegacyMaskingRuleRollup]:
    return query.apply(store.list())


class LegacyMaskingRuleRollupStep(Protocol):
    """One step of the legacy masking rule rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyMaskingRuleRollup, value: float) -> float: ...


@dataclass
class PercentLegacyMaskingRuleRollupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyMaskingRuleRollup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapLegacyMaskingRuleRollupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyMaskingRuleRollup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredLegacyMaskingRuleRollupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyMaskingRuleRollup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LegacyMaskingRuleRollupRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: LegacyMaskingRuleRollup, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class FlaggedLegacyMaskingRuleRollupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyMaskingRuleRollup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LocaleLegacyMaskingRuleRollupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: LegacyMaskingRuleRollup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class LegacyMaskingRuleRollupEngine:
    """Runs the legacy masking rule rollup steps in order and keeps a trace of each."""

    steps: list[LegacyMaskingRuleRollupStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LegacyMaskingRuleRollup) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyMaskingRuleRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_legacy_masking_rule_rollup_engine(flags: Registry) -> LegacyMaskingRuleRollupEngine:
    return LegacyMaskingRuleRollupEngine(
        steps=[PercentLegacyMaskingRuleRollupAdjuster(percent=-19.9), CapLegacyMaskingRuleRollupAdjuster(cap=21580.0), TieredLegacyMaskingRuleRollupAdjuster(bounds=[884.0, 6193.0], rates=[1.05, 1.03]), LegacyMaskingRuleRollupRevisionOffsetAdjuster(weight=1.19), FlaggedLegacyMaskingRuleRollupAdjuster(flags=flags, flag="legacy-masking-rule-rollup-strict", percent=2.6), LocaleLegacyMaskingRuleRollupAdjuster(factors={"central": 0.86, "west": 1.05, "retail": 0.94})],
        trace=[],
        floor=4.0,
        ceiling=42690.9,
    )


@dataclass
class LegacyMaskingRuleRollupView:
    """How screens and exports show a legacy masking rule rollup."""

    code_text: str
    title: str
    retries: str
    updated_at: str
    accuracy: str
    revision: str
    partition_text: str
    pinned: str
    locale: str
    dataset_id: str
    window_days_text: str
    status_label: str


def to_legacy_masking_rule_rollup_view(item: LegacyMaskingRuleRollup) -> LegacyMaskingRuleRollupView:
    return LegacyMaskingRuleRollupView(
        code_text=item.code,
        title=truncate(item.title, 80),
        retries=str(item.retries),
        updated_at=str(item.updated_at),
        accuracy=format(item.accuracy, ".2f"),
        revision=str(item.revision),
        partition_text=item.partition,
        pinned=f"{item.pinned}",
        locale=item.locale,
        dataset_id=item.dataset_id,
        window_days_text=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_masking_rule_rollup_views(items: list[LegacyMaskingRuleRollup]) -> list[LegacyMaskingRuleRollupView]:
    views: list[LegacyMaskingRuleRollupView] = []
    for item in items:
        views.append(to_legacy_masking_rule_rollup_view(item))
    return views


def sum_legacy_masking_rule_rollup_view(view: LegacyMaskingRuleRollupView) -> float:
    parsed_retries = int(view.retries)
    parsed_updated_at = int(view.updated_at)
    parsed_accuracy = float(view.accuracy)
    return float(parsed_retries) + float(parsed_updated_at) + parsed_accuracy


@dataclass
class LegacyMaskingRuleRollupReport:
    """Totals of legacy masking rule rollups by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_legacy_masking_rule_rollup_report(
    title: str,
    items: list[LegacyMaskingRuleRollup],
    clock: Clock,
) -> LegacyMaskingRuleRollupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_exposure()
        counts[key] = counts.get(key, 0) + 1
    return LegacyMaskingRuleRollupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LegacyMaskingRuleRollupService:
    """Moves legacy masking rule rollups through their life cycle and keeps a journal of what it did."""

    store: LegacyMaskingRuleRollupStore
    validator: LegacyMaskingRuleRollupValidator
    clock: Clock
    journal: list[str]
    engine: LegacyMaskingRuleRollupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy masking rule rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyMaskingRuleRollupStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy masking rule rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyMaskingRuleRollupStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy masking rule rollup {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_legacy_masking_rule_rollup_service(
    store: LegacyMaskingRuleRollupStore,
    clock: Clock,
    flags: Registry,
) -> LegacyMaskingRuleRollupService:
    return LegacyMaskingRuleRollupService(
        store=store,
        validator=default_legacy_masking_rule_rollup_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_masking_rule_rollup_engine(flags),
    )


def normalize_legacy_masking_rule_rollup_code(code: str) -> str:
    """Puts a legacy masking rule rollup code in its canonical LMRR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LMRR-"):
        return clean
    return f"LMRR-{clean.replace(' ', '-')}"


def legacy_masking_rule_rollup_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 62416.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 62416.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_legacy_masking_rule_rollup(score: float) -> str:
    """Names the band a legacy masking rule rollup score falls in."""
    if score < 2.5:
        return "low"
    if score < 23.0:
        return "watch"
    if score < 42.9:
        return "critical"
    if score < 98.2:
        return "minimal"
    return "elevated"


def merge_legacy_masking_rule_rollup_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_adaptive_purpose_policies_for_rollup(items: list[AdaptivePurposePolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_legacy_masking_rule_rollups_from_policy(
    items: list[AdaptivePurposePolicy],
) -> list[LegacyMaskingRuleRollup]:
    out: list[LegacyMaskingRuleRollup] = []
    for item in items:
        derived = new_legacy_masking_rule_rollup(item.code + "-next", item.label())
        out.append(derived)
    return out


def score_legacy_masking_rule_rollup(item: LegacyMaskingRuleRollup) -> float:
    return adaptive_purpose_policy_weight(4, True)
