"""Weighted glossary term quotas: the record, its validation rules, stores, calculation, views, reports, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.tag_policy.agreement.global_tag_policy_variance import (
    normalize_global_tag_policy_variance_code,
)
from acme_data.domains.catalogops.tag_policy.agreement.tag_policy_agreement import TagPolicyAgreement
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedGlossaryTermQuotaStatus(StrEnum):
    """Where a weighted glossary term quota is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class WeightedGlossaryTermQuota:
    """The record of a weighted glossary term quota and its current status."""

    code: str
    title: str
    description: str
    score: float
    partition: str
    grace_days: int
    status: WeightedGlossaryTermQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedGlossaryTermQuotaStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: WeightedGlossaryTermQuotaStatus) -> bool:
        match self.status:
            case WeightedGlossaryTermQuotaStatus.DRAFT:
                return next_ == WeightedGlossaryTermQuotaStatus.SUSPENDED
            case WeightedGlossaryTermQuotaStatus.PENDING:
                match next_:
                    case WeightedGlossaryTermQuotaStatus.CLOSED:
                        return True
                return False
            case WeightedGlossaryTermQuotaStatus.ACTIVE:
                match next_:
                    case WeightedGlossaryTermQuotaStatus.SUSPENDED | WeightedGlossaryTermQuotaStatus.CLOSED:
                        return True
                return False
            case WeightedGlossaryTermQuotaStatus.SUSPENDED:
                return next_ == WeightedGlossaryTermQuotaStatus.CLOSED
        return False

    def move_to(self, next_: WeightedGlossaryTermQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted glossary term quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def effective_exposure(self) -> float:
        return round(float(self.grace_days) * self.score, 2)

    def copy(self) -> WeightedGlossaryTermQuota:
        return WeightedGlossaryTermQuota(
            code=self.code,
            title=self.title,
            description=self.description,
            score=self.score,
            partition=self.partition,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_weighted_glossary_term_quota(code: str, title: str) -> WeightedGlossaryTermQuota:
    """Starts a weighted glossary term quota in status draft."""
    return WeightedGlossaryTermQuota(
        code=code,
        title=title,
        description="",
        score=0.0,
        partition="",
        grace_days=0,
        status=WeightedGlossaryTermQuotaStatus.DRAFT,
    )


class WeightedGlossaryTermQuotaRule(Protocol):
    """A rule a weighted glossary term quota must pass. Check returns its problems, or none."""

    def check(self, item: WeightedGlossaryTermQuota) -> list[str]: ...


@dataclass
class WeightedGlossaryTermQuotaRequiredPartitionRule:
    message: str

    def check(self, item: WeightedGlossaryTermQuota) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedGlossaryTermQuotaGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: WeightedGlossaryTermQuota) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class WeightedGlossaryTermQuotaPartitionLengthRule:
    max_length: int

    def check(self, item: WeightedGlossaryTermQuota) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedGlossaryTermQuotaValidator:
    """Runs every rule of a weighted glossary term quota."""

    rules: list[WeightedGlossaryTermQuotaRule]

    def validate(self, item: WeightedGlossaryTermQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedGlossaryTermQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedGlossaryTermQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_glossary_term_quota_validator() -> WeightedGlossaryTermQuotaValidator:
    return WeightedGlossaryTermQuotaValidator(
        rules=[WeightedGlossaryTermQuotaRequiredPartitionRule(message="weighted glossary term quota needs this field"), WeightedGlossaryTermQuotaGraceDaysRangeRule(min=16, max=16), WeightedGlossaryTermQuotaPartitionLengthRule(max_length=32)],
    )


class WeightedGlossaryTermQuotaStore(Protocol):
    """Keeps weighted glossary term quotas by code."""

    def find(self, code: str) -> WeightedGlossaryTermQuota | None: ...

    def save(self, item: WeightedGlossaryTermQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedGlossaryTermQuota]: ...


@dataclass
class MemoryWeightedGlossaryTermQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedGlossaryTermQuota]
    order: list[str]

    def find(self, code: str) -> WeightedGlossaryTermQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedGlossaryTermQuota) -> None:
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

    def list(self) -> list[WeightedGlossaryTermQuota]:
        out: list[WeightedGlossaryTermQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_glossary_term_quota_store() -> WeightedGlossaryTermQuotaStore:
    return MemoryWeightedGlossaryTermQuotaStore(items={}, order=[])


@dataclass
class CachedWeightedGlossaryTermQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedGlossaryTermQuotaStore
    entries: dict[str, WeightedGlossaryTermQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedGlossaryTermQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedGlossaryTermQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedGlossaryTermQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedGlossaryTermQuota]:
        return self.inner.list()


def new_cached_weighted_glossary_term_quota_store(
    inner: MemoryWeightedGlossaryTermQuotaStore,
    ttl: int,
    clock: Clock,
) -> WeightedGlossaryTermQuotaStore:
    return CachedWeightedGlossaryTermQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedGlossaryTermQuotaQuery:
    """Selects weighted glossary term quotas. Empty fields match all."""

    title: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedGlossaryTermQuota) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedGlossaryTermQuota]) -> list[WeightedGlossaryTermQuota]:
        matched: list[WeightedGlossaryTermQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_glossary_term_quotas(
    store: WeightedGlossaryTermQuotaStore,
    query: WeightedGlossaryTermQuotaQuery,
) -> list[WeightedGlossaryTermQuota]:
    return query.apply(store.list())


class WeightedGlossaryTermQuotaFactor(Protocol):
    """One step of the weighted glossary term quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedGlossaryTermQuota, value: float) -> float: ...


@dataclass
class PercentWeightedGlossaryTermQuotaAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedGlossaryTermQuota, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedWeightedGlossaryTermQuotaAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedGlossaryTermQuota, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingWeightedGlossaryTermQuotaAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedGlossaryTermQuota, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TitleWeightedGlossaryTermQuotaAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: WeightedGlossaryTermQuota, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class WeightedGlossaryTermQuotaEngine:
    """Runs the weighted glossary term quota steps in order and keeps a trace of each."""

    steps: list[WeightedGlossaryTermQuotaFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: WeightedGlossaryTermQuota) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedGlossaryTermQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_weighted_glossary_term_quota_engine(flags: Registry) -> WeightedGlossaryTermQuotaEngine:
    return WeightedGlossaryTermQuotaEngine(
        steps=[PercentWeightedGlossaryTermQuotaAdjuster(percent=18.7), FlaggedWeightedGlossaryTermQuotaAdjuster(flags=flags, flag="weighted-glossary-term-quota-global", percent=3.8), RoundingWeightedGlossaryTermQuotaAdjuster(step=0.1), TitleWeightedGlossaryTermQuotaAdjuster(factors={"west": 1.01, "central": 0.74, "online": 1.1})],
        trace=[],
        floor=2.3,
        ceiling=42679.8,
    )


@dataclass
class WeightedGlossaryTermQuotaView:
    """How screens and exports show a weighted glossary term quota."""

    code_text: str
    title_text: str
    description: str
    score_text: str
    partition: str
    grace_days: str
    status_label: str


def to_weighted_glossary_term_quota_view(item: WeightedGlossaryTermQuota) -> WeightedGlossaryTermQuotaView:
    return WeightedGlossaryTermQuotaView(
        code_text=item.code,
        title_text=item.title,
        description=truncate(item.description, 64),
        score_text=format(item.score, ".2f"),
        partition=truncate(item.partition, 40),
        grace_days=str(item.grace_days),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_glossary_term_quota_views(
    items: list[WeightedGlossaryTermQuota],
) -> list[WeightedGlossaryTermQuotaView]:
    views: list[WeightedGlossaryTermQuotaView] = []
    for item in items:
        views.append(to_weighted_glossary_term_quota_view(item))
    return views


def sum_weighted_glossary_term_quota_view(view: WeightedGlossaryTermQuotaView) -> float:
    parsed_score = float(view.score_text)
    parsed_grace_days = int(view.grace_days)
    return parsed_score + float(parsed_grace_days)


@dataclass
class WeightedGlossaryTermQuotaReport:
    """Totals of weighted glossary term quotas by title."""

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


def build_weighted_glossary_term_quota_report(
    title: str,
    items: list[WeightedGlossaryTermQuota],
    clock: Clock,
) -> WeightedGlossaryTermQuotaReport:
    groups: dict[str, list[WeightedGlossaryTermQuota]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[WeightedGlossaryTermQuota] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_exposure()), 2)
        counts[key] = len(members)
    return WeightedGlossaryTermQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_weighted_glossary_term_quota_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_weighted_glossary_term_quota_code(code: str) -> str:
    """Puts a weighted glossary term quota code in its canonical WGTQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WGTQ-"):
        return clean
    return f"WGTQ-{clean.replace(' ', '-')}"


def classify_weighted_glossary_term_quota(score: float) -> str:
    """Names the band a weighted glossary term quota score falls in."""
    if score < 35.5:
        return "minimal"
    if score < 64.5:
        return "watch"
    if score < 82.5:
        return "elevated"
    return "low"


def weighted_glossary_term_quota_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_tag_policy_agreements_for_quota(items: list[TagPolicyAgreement]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_weighted_glossary_term_quotas_from_agreement(
    items: list[TagPolicyAgreement],
) -> list[WeightedGlossaryTermQuota]:
    out: list[WeightedGlossaryTermQuota] = []
    for item in items:
        derived = new_weighted_glossary_term_quota(item.code + "-draft", item.label())
        out.append(derived)
    return out


def derive_weighted_glossary_term_quota(item: WeightedGlossaryTermQuota) -> str:
    return normalize_global_tag_policy_variance_code(item.code)
