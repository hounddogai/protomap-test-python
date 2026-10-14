"""Scheduled check run bundles: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.expectation.expectation_ledger.capped_expectation_score import (
    capped_expectation_score_weight,
)
from acme_data.domains.quality.expectation.expectation_ledger.pending_expectation_score import (
    PendingExpectationScore,
)
from acme_data.domains.quality.profile.claim.primary_profile_claim import primary_profile_claim_bucket
from acme_data.domains.quality.profile.claim.profile_adjustment import ProfileAdjustment
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ScheduledCheckRunBundleStatus(StrEnum):
    """Where a scheduled check run bundle is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ScheduledCheckRunBundle:
    """One scheduled check run bundle, with what the planners need to act on it."""

    code: str
    title: str
    currency: str
    created_at: int
    feature_name: str
    floor_value: float
    external_ref: str
    revision: int
    partition: str
    checksum: str
    status: ScheduledCheckRunBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledCheckRunBundleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledCheckRunBundleStatus) -> bool:
        match self.status:
            case ScheduledCheckRunBundleStatus.CREATED:
                return next_ == ScheduledCheckRunBundleStatus.RETIRED
            case ScheduledCheckRunBundleStatus.VALIDATED:
                match next_:
                    case ScheduledCheckRunBundleStatus.PUBLISHED | ScheduledCheckRunBundleStatus.RETIRED:
                        return True
                return False
            case ScheduledCheckRunBundleStatus.PUBLISHED:
                return next_ == ScheduledCheckRunBundleStatus.RETIRED
        return False

    def move_to(self, next_: ScheduledCheckRunBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled check run bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{'scheduled check run bundle'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(self.floor_value - float(self.revision), 2)

    def copy(self) -> ScheduledCheckRunBundle:
        return ScheduledCheckRunBundle(
            code=self.code,
            title=self.title,
            currency=self.currency,
            created_at=self.created_at,
            feature_name=self.feature_name,
            floor_value=self.floor_value,
            external_ref=self.external_ref,
            revision=self.revision,
            partition=self.partition,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_scheduled_check_run_bundle(code: str, title: str) -> ScheduledCheckRunBundle:
    """Starts a scheduled check run bundle in status created."""
    return ScheduledCheckRunBundle(
        code=code,
        title=title,
        currency="",
        created_at=0,
        feature_name="",
        floor_value=0.0,
        external_ref="",
        revision=0,
        partition="",
        checksum="",
        status=ScheduledCheckRunBundleStatus.CREATED,
    )


class ScheduledCheckRunBundleRule(Protocol):
    """A rule a scheduled check run bundle must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledCheckRunBundle) -> list[str]: ...


@dataclass
class ScheduledCheckRunBundleRequiredCurrencyRule:
    message: str

    def check(self, item: ScheduledCheckRunBundle) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledCheckRunBundleCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledCheckRunBundle) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class ScheduledCheckRunBundleAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ScheduledCheckRunBundle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is expired"]
        return []


@dataclass
class ScheduledCheckRunBundleRequiredTitleRule:
    message: str

    def check(self, item: ScheduledCheckRunBundle) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledCheckRunBundleFeatureNameLengthRule:
    max_length: int

    def check(self, item: ScheduledCheckRunBundle) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledCheckRunBundleRevisionRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledCheckRunBundle) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class ScheduledCheckRunBundleValidator:
    """Runs every rule of a scheduled check run bundle."""

    rules: list[ScheduledCheckRunBundleRule]

    def validate(self, item: ScheduledCheckRunBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledCheckRunBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledCheckRunBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_check_run_bundle_validator() -> ScheduledCheckRunBundleValidator:
    return ScheduledCheckRunBundleValidator(
        rules=[ScheduledCheckRunBundleRequiredCurrencyRule(message="scheduled check run bundle needs this field"), ScheduledCheckRunBundleCreatedAtRangeRule(min=32, max=1000), ScheduledCheckRunBundleAllowedCodeRule(allowed=[]), ScheduledCheckRunBundleRequiredTitleRule(message="scheduled check run bundle needs this field"), ScheduledCheckRunBundleFeatureNameLengthRule(max_length=3600), ScheduledCheckRunBundleRevisionRangeRule(min=32, max=32)],
    )


class ScheduledCheckRunBundleStore(Protocol):
    """Keeps scheduled check run bundles by code."""

    def find(self, code: str) -> ScheduledCheckRunBundle | None: ...

    def save(self, item: ScheduledCheckRunBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledCheckRunBundle]: ...


@dataclass
class MemoryScheduledCheckRunBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledCheckRunBundle]
    order: list[str]

    def find(self, code: str) -> ScheduledCheckRunBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledCheckRunBundle) -> None:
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

    def list(self) -> list[ScheduledCheckRunBundle]:
        out: list[ScheduledCheckRunBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_check_run_bundle_store() -> ScheduledCheckRunBundleStore:
    return MemoryScheduledCheckRunBundleStore(items={}, order=[])


@dataclass
class CachedScheduledCheckRunBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledCheckRunBundleStore
    entries: dict[str, ScheduledCheckRunBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledCheckRunBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledCheckRunBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledCheckRunBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledCheckRunBundle]:
        return self.inner.list()


def new_cached_scheduled_check_run_bundle_store(
    inner: MemoryScheduledCheckRunBundleStore,
    ttl: int,
    clock: Clock,
) -> ScheduledCheckRunBundleStore:
    return CachedScheduledCheckRunBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledCheckRunBundleQuery:
    """Selects scheduled check run bundles. Empty fields match all."""

    title: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledCheckRunBundle) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledCheckRunBundle]) -> list[ScheduledCheckRunBundle]:
        matched: list[ScheduledCheckRunBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_check_run_bundles(
    store: ScheduledCheckRunBundleStore,
    query: ScheduledCheckRunBundleQuery,
) -> list[ScheduledCheckRunBundle]:
    return query.apply(store.list())


class ScheduledCheckRunBundleAdjuster(Protocol):
    """One step of the scheduled check run bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledCheckRunBundle, value: float) -> float: ...


@dataclass
class MinimumScheduledCheckRunBundleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledCheckRunBundle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentScheduledCheckRunBundleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledCheckRunBundle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedScheduledCheckRunBundleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledCheckRunBundle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledCheckRunBundleEngine:
    """Runs the scheduled check run bundle steps in order and keeps a trace of each."""

    steps: list[ScheduledCheckRunBundleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ScheduledCheckRunBundle) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledCheckRunBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_scheduled_check_run_bundle_engine(flags: Registry) -> ScheduledCheckRunBundleEngine:
    return ScheduledCheckRunBundleEngine(
        steps=[MinimumScheduledCheckRunBundleAdjuster(minimum=13.4), PercentScheduledCheckRunBundleAdjuster(percent=-14.3), FlaggedScheduledCheckRunBundleAdjuster(flags=flags, flag="scheduled-check-run-bundle-primary", percent=-2.3)],
        trace=[],
        floor=0.5,
        ceiling=76432.6,
    )


@dataclass
class ScheduledCheckRunBundleView:
    """How screens and exports show a scheduled check run bundle."""

    code: str
    title: str
    currency_text: str
    created_at: str
    feature_name: str
    floor_value_text: str
    external_ref_text: str
    revision: str
    partition: str
    checksum: str
    status_label: str


def to_scheduled_check_run_bundle_view(item: ScheduledCheckRunBundle) -> ScheduledCheckRunBundleView:
    return ScheduledCheckRunBundleView(
        code=item.code,
        title=item.title,
        currency_text=item.currency,
        created_at=str(item.created_at),
        feature_name=item.feature_name,
        floor_value_text=format(item.floor_value, ".2f"),
        external_ref_text=item.external_ref,
        revision=str(item.revision),
        partition=item.partition,
        checksum=truncate(item.checksum, 40),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_check_run_bundle_views(items: list[ScheduledCheckRunBundle]) -> list[ScheduledCheckRunBundleView]:
    views: list[ScheduledCheckRunBundleView] = []
    for item in items:
        views.append(to_scheduled_check_run_bundle_view(item))
    return views


def sum_scheduled_check_run_bundle_view(view: ScheduledCheckRunBundleView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_floor_value = float(view.floor_value_text)
    parsed_revision = int(view.revision)
    return float(parsed_created_at) + parsed_floor_value + float(parsed_revision)


@dataclass
class ScheduledCheckRunBundleReport:
    """Totals of scheduled check run bundles by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_scheduled_check_run_bundle_report(
    title: str,
    items: list[ScheduledCheckRunBundle],
    clock: Clock,
) -> ScheduledCheckRunBundleReport:
    groups: dict[str, list[ScheduledCheckRunBundle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledCheckRunBundle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_volume()), 2)
        counts[key] = len(members)
    return ScheduledCheckRunBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ScheduledCheckRunBundleDesk:
    """Moves scheduled check run bundles through their life cycle and keeps a journal of what it did."""

    store: ScheduledCheckRunBundleStore
    validator: ScheduledCheckRunBundleValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledCheckRunBundleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled check run bundle {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledCheckRunBundleStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled check run bundle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledCheckRunBundleStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled check run bundle {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_scheduled_check_run_bundle_desk(
    store: ScheduledCheckRunBundleStore,
    clock: Clock,
    flags: Registry,
) -> ScheduledCheckRunBundleDesk:
    return ScheduledCheckRunBundleDesk(
        store=store,
        validator=default_scheduled_check_run_bundle_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_check_run_bundle_engine(flags),
    )


def scheduled_check_run_bundle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 23828.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 23828.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_scheduled_check_run_bundle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-check-run-bundle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def scheduled_check_run_bundle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.54
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def scheduled_check_run_bundle_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_profile_adjustments_for_bundle(items: list[ProfileAdjustment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_scheduled_check_run_bundles_from_adjustment(
    items: list[ProfileAdjustment],
) -> list[ScheduledCheckRunBundle]:
    out: list[ScheduledCheckRunBundle] = []
    for item in items:
        derived = new_scheduled_check_run_bundle(item.code + "-draft", item.label())
        out.append(derived)
    return out


def plan_scheduled_check_run_bundle(item: ScheduledCheckRunBundle) -> str:
    return primary_profile_claim_bucket(item.adjusted_volume())


def summarize_pending_expectation_scores_for_bundle(items: list[PendingExpectationScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_scheduled_check_run_bundles_from_score(
    items: list[PendingExpectationScore],
) -> list[ScheduledCheckRunBundle]:
    out: list[ScheduledCheckRunBundle] = []
    for item in items:
        derived = new_scheduled_check_run_bundle(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def derive_scheduled_check_run_bundle(item: ScheduledCheckRunBundle) -> float:
    return capped_expectation_score_weight(3, True)
