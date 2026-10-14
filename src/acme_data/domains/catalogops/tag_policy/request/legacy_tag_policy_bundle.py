"""Legacy tag policy bundles: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LegacyTagPolicyBundleStatus(StrEnum):
    """Where a legacy tag policy bundle is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class LegacyTagPolicyBundle:
    """The record of a legacy tag policy bundle and its current status."""

    code: str
    name: str
    attempts: int
    score: float
    row_count: int
    segment: str
    status: LegacyTagPolicyBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyTagPolicyBundleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyTagPolicyBundleStatus) -> bool:
        match self.status:
            case LegacyTagPolicyBundleStatus.REQUESTED:
                return next_ == LegacyTagPolicyBundleStatus.GRANTED or next_ == LegacyTagPolicyBundleStatus.EXPIRED
            case LegacyTagPolicyBundleStatus.GRANTED:
                return next_ == LegacyTagPolicyBundleStatus.EXPIRED
            case LegacyTagPolicyBundleStatus.REVOKED:
                match next_:
                    case LegacyTagPolicyBundleStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyTagPolicyBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy tag policy bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'legacy tag policy bundle'} {self.code}"

    def net_value(self) -> float:
        return round(float(self.row_count) - self.score, 2)

    def copy(self) -> LegacyTagPolicyBundle:
        return LegacyTagPolicyBundle(
            code=self.code,
            name=self.name,
            attempts=self.attempts,
            score=self.score,
            row_count=self.row_count,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_legacy_tag_policy_bundle(code: str, name: str) -> LegacyTagPolicyBundle:
    """Starts a legacy tag policy bundle in status requested."""
    return LegacyTagPolicyBundle(
        code=code,
        name=name,
        attempts=0,
        score=0.0,
        row_count=0,
        segment="",
        status=LegacyTagPolicyBundleStatus.REQUESTED,
    )


class LegacyTagPolicyBundleRule(Protocol):
    """A rule a legacy tag policy bundle must pass. Check returns its problems, or none."""

    def check(self, item: LegacyTagPolicyBundle) -> list[str]: ...


@dataclass
class LegacyTagPolicyBundleRequiredNameRule:
    message: str

    def check(self, item: LegacyTagPolicyBundle) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyTagPolicyBundleRequiredSegmentRule:
    message: str

    def check(self, item: LegacyTagPolicyBundle) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyTagPolicyBundleCodeLengthRule:
    max_length: int

    def check(self, item: LegacyTagPolicyBundle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyTagPolicyBundleSegmentLengthRule:
    max_length: int

    def check(self, item: LegacyTagPolicyBundle) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyTagPolicyBundleValidator:
    """Runs every rule of a legacy tag policy bundle."""

    rules: list[LegacyTagPolicyBundleRule]

    def validate(self, item: LegacyTagPolicyBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyTagPolicyBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyTagPolicyBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_tag_policy_bundle_validator() -> LegacyTagPolicyBundleValidator:
    return LegacyTagPolicyBundleValidator(
        rules=[LegacyTagPolicyBundleRequiredNameRule(message="legacy tag policy bundle needs an entry"), LegacyTagPolicyBundleRequiredSegmentRule(message="legacy tag policy bundle needs a value"), LegacyTagPolicyBundleCodeLengthRule(max_length=32), LegacyTagPolicyBundleSegmentLengthRule(max_length=3600)],
    )


class LegacyTagPolicyBundleStore(Protocol):
    """Keeps legacy tag policy bundles by code."""

    def find(self, code: str) -> LegacyTagPolicyBundle | None: ...

    def save(self, item: LegacyTagPolicyBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyTagPolicyBundle]: ...


@dataclass
class MemoryLegacyTagPolicyBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyTagPolicyBundle]
    order: list[str]

    def find(self, code: str) -> LegacyTagPolicyBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyTagPolicyBundle) -> None:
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

    def list(self) -> list[LegacyTagPolicyBundle]:
        out: list[LegacyTagPolicyBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_tag_policy_bundle_store() -> LegacyTagPolicyBundleStore:
    return MemoryLegacyTagPolicyBundleStore(items={}, order=[])


@dataclass
class CachedLegacyTagPolicyBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyTagPolicyBundleStore
    entries: dict[str, LegacyTagPolicyBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyTagPolicyBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyTagPolicyBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyTagPolicyBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyTagPolicyBundle]:
        return self.inner.list()


def new_cached_legacy_tag_policy_bundle_store(
    inner: MemoryLegacyTagPolicyBundleStore,
    ttl: int,
    clock: Clock,
) -> LegacyTagPolicyBundleStore:
    return CachedLegacyTagPolicyBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyTagPolicyBundleQuery:
    """Selects legacy tag policy bundles. Empty fields match all."""

    segment: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyTagPolicyBundle) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyTagPolicyBundle]) -> list[LegacyTagPolicyBundle]:
        matched: list[LegacyTagPolicyBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_tag_policy_bundles(
    store: LegacyTagPolicyBundleStore,
    query: LegacyTagPolicyBundleQuery,
) -> list[LegacyTagPolicyBundle]:
    return query.apply(store.list())


class LegacyTagPolicyBundleStep(Protocol):
    """One step of the legacy tag policy bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyTagPolicyBundle, value: float) -> float: ...


@dataclass
class SegmentLegacyTagPolicyBundleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: LegacyTagPolicyBundle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredLegacyTagPolicyBundleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyTagPolicyBundle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumLegacyTagPolicyBundleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyTagPolicyBundle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LegacyTagPolicyBundleEngine:
    """Runs the legacy tag policy bundle steps in order and keeps a trace of each."""

    steps: list[LegacyTagPolicyBundleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LegacyTagPolicyBundle) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyTagPolicyBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_legacy_tag_policy_bundle_engine() -> LegacyTagPolicyBundleEngine:
    return LegacyTagPolicyBundleEngine(
        steps=[SegmentLegacyTagPolicyBundleAdjuster(factors={"west": 0.74}), TieredLegacyTagPolicyBundleAdjuster(bounds=[317.0, 2724.0, 9376.0], rates=[1.0, 1.03, 1.01]), MinimumLegacyTagPolicyBundleAdjuster(minimum=42.5)],
        trace=[],
        floor=3.8,
        ceiling=59778.4,
    )


@dataclass
class LegacyTagPolicyBundleView:
    """How screens and exports show a legacy tag policy bundle."""

    code_text: str
    name_text: str
    attempts_text: str
    score: str
    row_count: str
    segment: str
    status_label: str


def to_legacy_tag_policy_bundle_view(item: LegacyTagPolicyBundle) -> LegacyTagPolicyBundleView:
    return LegacyTagPolicyBundleView(
        code_text=item.code,
        name_text=truncate(item.name, 64),
        attempts_text=str(item.attempts),
        score=format(item.score, ".2f"),
        row_count=str(item.row_count),
        segment=truncate(item.segment, 40),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_tag_policy_bundle_views(items: list[LegacyTagPolicyBundle]) -> list[LegacyTagPolicyBundleView]:
    views: list[LegacyTagPolicyBundleView] = []
    for item in items:
        views.append(to_legacy_tag_policy_bundle_view(item))
    return views


def sum_legacy_tag_policy_bundle_view(view: LegacyTagPolicyBundleView) -> float:
    parsed_attempts = int(view.attempts_text)
    parsed_score = float(view.score)
    parsed_row_count = int(view.row_count)
    return float(parsed_attempts) + parsed_score + float(parsed_row_count)


@dataclass
class LegacyTagPolicyBundleReport:
    """Totals of legacy tag policy bundles by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_legacy_tag_policy_bundle_report(
    title: str,
    items: list[LegacyTagPolicyBundle],
    clock: Clock,
) -> LegacyTagPolicyBundleReport:
    groups: dict[str, list[LegacyTagPolicyBundle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyTagPolicyBundle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_value()), 2)
        counts[key] = len(members)
    return LegacyTagPolicyBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_legacy_tag_policy_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def legacy_tag_policy_bundle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 37167.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 37167.0:
            break
        spent += amount
        accepted += 1
    return accepted


def legacy_tag_policy_bundle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400
