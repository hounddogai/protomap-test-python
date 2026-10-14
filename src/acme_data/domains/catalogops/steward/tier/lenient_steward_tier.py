"""Lenient steward tiers: the record, its validation rules, stores, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.certification.policy.fallback_certification_policy import (
    FallbackCertificationPolicy,
)
from acme_data.domains.catalogops.certification.policy.pending_certification_template import (
    pending_certification_template_weight,
)
from acme_data.domains.catalogops.classification.classification_preference.default_classification_entry import (
    classify_default_classification_entry,
)
from acme_data.domains.catalogops.classification.classification_preference.seasonal_classification_ledger import (
    SeasonalClassificationLedger,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LenientStewardTierStatus(StrEnum):
    """Where a lenient steward tier is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LenientStewardTier:
    """The record of a lenient steward tier and its current status."""

    code: str
    label: str
    quantity: int
    revision: int
    external_ref: str
    drift: float
    status: LenientStewardTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientStewardTierStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LenientStewardTierStatus) -> bool:
        match self.status:
            case LenientStewardTierStatus.PLANNED:
                return next_ == LenientStewardTierStatus.SCHEDULED or next_ == LenientStewardTierStatus.CANCELLED
            case LenientStewardTierStatus.SCHEDULED:
                return next_ == LenientStewardTierStatus.IN_PROGRESS or next_ == LenientStewardTierStatus.CANCELLED
            case LenientStewardTierStatus.IN_PROGRESS:
                return next_ == LenientStewardTierStatus.COMPLETED
            case LenientStewardTierStatus.COMPLETED:
                match next_:
                    case LenientStewardTierStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientStewardTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient steward tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def effective_volume(self) -> float:
        return round(float(self.revision) * self.drift, 2)

    def copy(self) -> LenientStewardTier:
        return LenientStewardTier(
            code=self.code,
            label=self.label,
            quantity=self.quantity,
            revision=self.revision,
            external_ref=self.external_ref,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_lenient_steward_tier(code: str, label: str) -> LenientStewardTier:
    """Starts a lenient steward tier in status planned."""
    return LenientStewardTier(
        code=code,
        label=label,
        quantity=0,
        revision=0,
        external_ref="",
        drift=0.0,
        status=LenientStewardTierStatus.PLANNED,
    )


class LenientStewardTierRule(Protocol):
    """A rule a lenient steward tier must pass. Check returns its problems, or none."""

    def check(self, item: LenientStewardTier) -> list[str]: ...


@dataclass
class LenientStewardTierDriftRangeRule:
    min: float
    max: float

    def check(self, item: LenientStewardTier) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class LenientStewardTierExternalRefLengthRule:
    max_length: int

    def check(self, item: LenientStewardTier) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientStewardTierCodeLengthRule:
    max_length: int

    def check(self, item: LenientStewardTier) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientStewardTierLabelLengthRule:
    max_length: int

    def check(self, item: LenientStewardTier) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientStewardTierRequiredLabelRule:
    message: str

    def check(self, item: LenientStewardTier) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientStewardTierValidator:
    """Runs every rule of a lenient steward tier."""

    rules: list[LenientStewardTierRule]

    def validate(self, item: LenientStewardTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientStewardTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientStewardTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_steward_tier_validator() -> LenientStewardTierValidator:
    return LenientStewardTierValidator(
        rules=[LenientStewardTierDriftRangeRule(min=0.1, max=3749.7), LenientStewardTierExternalRefLengthRule(max_length=255), LenientStewardTierCodeLengthRule(max_length=120), LenientStewardTierLabelLengthRule(max_length=80), LenientStewardTierRequiredLabelRule(message="lenient steward tier needs an entry")],
    )


class LenientStewardTierStore(Protocol):
    """Keeps lenient steward tiers by code."""

    def find(self, code: str) -> LenientStewardTier | None: ...

    def save(self, item: LenientStewardTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientStewardTier]: ...


@dataclass
class MemoryLenientStewardTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientStewardTier]
    order: list[str]

    def find(self, code: str) -> LenientStewardTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientStewardTier) -> None:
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

    def list(self) -> list[LenientStewardTier]:
        out: list[LenientStewardTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_steward_tier_store() -> LenientStewardTierStore:
    return MemoryLenientStewardTierStore(items={}, order=[])


@dataclass
class CachedLenientStewardTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientStewardTierStore
    entries: dict[str, LenientStewardTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientStewardTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientStewardTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientStewardTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientStewardTier]:
        return self.inner.list()


def new_cached_lenient_steward_tier_store(
    inner: MemoryLenientStewardTierStore,
    ttl: int,
    clock: Clock,
) -> LenientStewardTierStore:
    return CachedLenientStewardTierStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientStewardTierQuery:
    """Selects lenient steward tiers. Empty fields match all."""

    label: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientStewardTier) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientStewardTier]) -> list[LenientStewardTier]:
        matched: list[LenientStewardTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_steward_tiers(
    store: LenientStewardTierStore,
    query: LenientStewardTierQuery,
) -> list[LenientStewardTier]:
    return query.apply(store.list())


class LenientStewardTierAdjuster(Protocol):
    """One step of the lenient steward tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientStewardTier, value: float) -> float: ...


@dataclass
class MinimumLenientStewardTierAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientStewardTier, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedLenientStewardTierAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientStewardTier, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapLenientStewardTierAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientStewardTier, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingLenientStewardTierAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientStewardTier, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LenientStewardTierDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: LenientStewardTier, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class LenientStewardTierEngine:
    """Runs the lenient steward tier steps in order and keeps a trace of each."""

    steps: list[LenientStewardTierAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LenientStewardTier) -> float:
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

    def evaluate_all(self, items: list[LenientStewardTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_lenient_steward_tier_engine(flags: Registry) -> LenientStewardTierEngine:
    return LenientStewardTierEngine(
        steps=[MinimumLenientStewardTierAdjuster(minimum=31.4), FlaggedLenientStewardTierAdjuster(flags=flags, flag="lenient-steward-tier-seasonal", percent=-3.9), CapLenientStewardTierAdjuster(cap=14790.0), RoundingLenientStewardTierAdjuster(step=0.05), LenientStewardTierDriftOffsetAdjuster(weight=0.67)],
        trace=[],
        floor=3.8,
        ceiling=25264.4,
    )


@dataclass
class LenientStewardTierView:
    """How screens and exports show a lenient steward tier."""

    code: str
    label_text: str
    quantity_text: str
    revision: str
    external_ref_text: str
    drift: str
    status_label: str


def to_lenient_steward_tier_view(item: LenientStewardTier) -> LenientStewardTierView:
    return LenientStewardTierView(
        code=item.code,
        label_text=item.label,
        quantity_text=str(item.quantity),
        revision=str(item.revision),
        external_ref_text=truncate(item.external_ref, 40),
        drift=format(item.drift, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_steward_tier_views(items: list[LenientStewardTier]) -> list[LenientStewardTierView]:
    views: list[LenientStewardTierView] = []
    for item in items:
        views.append(to_lenient_steward_tier_view(item))
    return views


def sum_lenient_steward_tier_view(view: LenientStewardTierView) -> float:
    parsed_quantity = int(view.quantity_text)
    parsed_revision = int(view.revision)
    parsed_drift = float(view.drift)
    return float(parsed_quantity) + float(parsed_revision) + parsed_drift


@dataclass
class LenientStewardTierReport:
    """Totals of lenient steward tiers by label."""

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


def build_lenient_steward_tier_report(
    title: str,
    items: list[LenientStewardTier],
    clock: Clock,
) -> LenientStewardTierReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_volume()
        counts[key] = counts.get(key, 0) + 1
    return LenientStewardTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_lenient_steward_tier() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-steward-tier")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_lenient_steward_tier(score: float) -> str:
    """Names the band a lenient steward tier score falls in."""
    if score < 43.2:
        return "high"
    if score < 65.2:
        return "watch"
    return "critical"


def lenient_steward_tier_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 46243.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 46243.0:
            break
        spent += amount
        accepted += 1
    return accepted


def lenient_steward_tier_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def summarize_fallback_certification_policies_for_tier(
    items: list[FallbackCertificationPolicy],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_lenient_steward_tiers_from_policy(items: list[FallbackCertificationPolicy]) -> list[LenientStewardTier]:
    out: list[LenientStewardTier] = []
    for item in items:
        derived = new_lenient_steward_tier(item.code + "-draft", item.label())
        out.append(derived)
    return out


def normalize_lenient_steward_tier(item: LenientStewardTier) -> float:
    return pending_certification_template_weight(5, True)


def summarize_seasonal_classification_ledgers_for_tier(
    items: list[SeasonalClassificationLedger],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_lenient_steward_tiers_from_ledger(items: list[SeasonalClassificationLedger]) -> list[LenientStewardTier]:
    out: list[LenientStewardTier] = []
    for item in items:
        derived = new_lenient_steward_tier(item.code + "-copy", item.label())
        out.append(derived)
    return out


def classify_lenient_steward_tier_extra(item: LenientStewardTier) -> str:
    return classify_default_classification_entry(item.effective_volume())
