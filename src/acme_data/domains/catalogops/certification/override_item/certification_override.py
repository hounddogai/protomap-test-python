"""Certification overrides: the record, its validation rules, stores, calculation, views, reports, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.glossary_term.cycle.fallback_glossary_term_exception import (
    FallbackGlossaryTermException,
)
from acme_data.domains.catalogops.glossary_term.cycle.glossary_term_plan import glossary_term_plan_bucket
from acme_data.domains.catalogops.tag_policy.quota.tag_policy_summary import tag_policy_summary_bucket
from acme_data.domains.catalogops.tag_policy.quota.tag_policy_variance import TagPolicyVariance
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CertificationOverrideStatus(StrEnum):
    """Where a certification override is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CertificationOverride:
    """A certification override. Its code is unique within a tenant."""

    code: str
    name: str
    currency: str
    limit: int
    watermark: int
    feature_name: str
    discount: float
    status: CertificationOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CertificationOverrideStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CertificationOverrideStatus) -> bool:
        match self.status:
            case CertificationOverrideStatus.PROPOSED:
                match next_:
                    case CertificationOverrideStatus.APPROVED | CertificationOverrideStatus.WITHDRAWN:
                        return True
                return False
            case CertificationOverrideStatus.APPROVED:
                match next_:
                    case CertificationOverrideStatus.REJECTED | CertificationOverrideStatus.WITHDRAWN:
                        return True
                return False
            case CertificationOverrideStatus.REJECTED:
                match next_:
                    case CertificationOverrideStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: CertificationOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"certification override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def effective_total(self) -> float:
        return round(float(self.limit) + float(self.watermark), 2)

    def copy(self) -> CertificationOverride:
        return CertificationOverride(
            code=self.code,
            name=self.name,
            currency=self.currency,
            limit=self.limit,
            watermark=self.watermark,
            feature_name=self.feature_name,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_certification_override(code: str, name: str) -> CertificationOverride:
    """Starts a certification override in status proposed."""
    return CertificationOverride(
        code=code,
        name=name,
        currency="",
        limit=0,
        watermark=0,
        feature_name="",
        discount=0.0,
        status=CertificationOverrideStatus.PROPOSED,
    )


class CertificationOverrideRule(Protocol):
    """A rule a certification override must pass. Check returns its problems, or none."""

    def check(self, item: CertificationOverride) -> list[str]: ...


@dataclass
class CertificationOverrideRequiredFeatureNameRule:
    message: str

    def check(self, item: CertificationOverride) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationOverrideRequiredCurrencyRule:
    message: str

    def check(self, item: CertificationOverride) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationOverrideCurrencyLengthRule:
    max_length: int

    def check(self, item: CertificationOverride) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CertificationOverrideValidator:
    """Runs every rule of a certification override."""

    rules: list[CertificationOverrideRule]

    def validate(self, item: CertificationOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CertificationOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CertificationOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_certification_override_validator() -> CertificationOverrideValidator:
    return CertificationOverrideValidator(
        rules=[CertificationOverrideRequiredFeatureNameRule(message="certification override needs an entry"), CertificationOverrideRequiredCurrencyRule(message="certification override needs this field"), CertificationOverrideCurrencyLengthRule(max_length=64)],
    )


class CertificationOverrideStore(Protocol):
    """Keeps certification overrides by code."""

    def find(self, code: str) -> CertificationOverride | None: ...

    def save(self, item: CertificationOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CertificationOverride]: ...


@dataclass
class MemoryCertificationOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CertificationOverride]
    order: list[str]

    def find(self, code: str) -> CertificationOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CertificationOverride) -> None:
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

    def list(self) -> list[CertificationOverride]:
        out: list[CertificationOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_certification_override_store() -> CertificationOverrideStore:
    return MemoryCertificationOverrideStore(items={}, order=[])


@dataclass
class CachedCertificationOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCertificationOverrideStore
    entries: dict[str, CertificationOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CertificationOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CertificationOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CertificationOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CertificationOverride]:
        return self.inner.list()


def new_cached_certification_override_store(
    inner: MemoryCertificationOverrideStore,
    ttl: int,
    clock: Clock,
) -> CertificationOverrideStore:
    return CachedCertificationOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CertificationOverrideQuery:
    """Selects certification overrides. Empty fields match all."""

    name: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: CertificationOverride) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CertificationOverride]) -> list[CertificationOverride]:
        matched: list[CertificationOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_certification_overrides(
    store: CertificationOverrideStore,
    query: CertificationOverrideQuery,
) -> list[CertificationOverride]:
    return query.apply(store.list())


class CertificationOverrideFactor(Protocol):
    """One step of the certification override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CertificationOverride, value: float) -> float: ...


@dataclass
class NameCertificationOverrideAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: CertificationOverride, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedCertificationOverrideAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CertificationOverride, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingCertificationOverrideAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CertificationOverride, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CertificationOverrideDiscountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus discount times {self.weight}"

    def adjust(self, item: CertificationOverride, value: float) -> float:
        return value + item.discount * self.weight


@dataclass
class CapCertificationOverrideAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CertificationOverride, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CertificationOverrideEngine:
    """Runs the certification override steps in order and keeps a trace of each."""

    steps: list[CertificationOverrideFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CertificationOverride) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CertificationOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_certification_override_engine(flags: Registry) -> CertificationOverrideEngine:
    return CertificationOverrideEngine(
        steps=[NameCertificationOverrideAdjuster(factors={"online": 0.95, "south": 0.73, "east": 1.11}), FlaggedCertificationOverrideAdjuster(flags=flags, flag="certification-override-legacy", percent=4.8), RoundingCertificationOverrideAdjuster(step=0.25), CertificationOverrideDiscountOffsetAdjuster(weight=0.88), CapCertificationOverrideAdjuster(cap=26088.0)],
        trace=[],
        floor=0.4,
        ceiling=33995.9,
    )


@dataclass
class CertificationOverrideView:
    """How screens and exports show a certification override."""

    code: str
    name: str
    currency_text: str
    limit: str
    watermark: str
    feature_name_text: str
    discount: str
    status_label: str


def to_certification_override_view(item: CertificationOverride) -> CertificationOverrideView:
    return CertificationOverrideView(
        code=item.code,
        name=truncate(item.name, 120),
        currency_text=truncate(item.currency, 80),
        limit=str(item.limit),
        watermark=str(item.watermark),
        feature_name_text=item.feature_name,
        discount=format(item.discount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_certification_override_views(items: list[CertificationOverride]) -> list[CertificationOverrideView]:
    views: list[CertificationOverrideView] = []
    for item in items:
        views.append(to_certification_override_view(item))
    return views


def sum_certification_override_view(view: CertificationOverrideView) -> float:
    parsed_limit = int(view.limit)
    parsed_watermark = int(view.watermark)
    parsed_discount = float(view.discount)
    return float(parsed_limit) + float(parsed_watermark) + parsed_discount


@dataclass
class CertificationOverrideReport:
    """Totals of certification overrides by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_certification_override_report(
    title: str,
    items: list[CertificationOverride],
    clock: Clock,
) -> CertificationOverrideReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return CertificationOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def certification_override_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.73
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_certification_override_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_fallback_glossary_term_exceptions_for_override(
    items: list[FallbackGlossaryTermException],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_certification_overrides_from_exception(
    items: list[FallbackGlossaryTermException],
) -> list[CertificationOverride]:
    out: list[CertificationOverride] = []
    for item in items:
        derived = new_certification_override(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def derive_certification_override(item: CertificationOverride) -> str:
    return glossary_term_plan_bucket(item.effective_total())


def summarize_tag_policy_variances_for_override(items: list[TagPolicyVariance]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_certification_overrides_from_variance(items: list[TagPolicyVariance]) -> list[CertificationOverride]:
    out: list[CertificationOverride] = []
    for item in items:
        derived = new_certification_override(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def assign_certification_override(item: CertificationOverride) -> str:
    return tag_policy_summary_bucket(item.effective_total())
