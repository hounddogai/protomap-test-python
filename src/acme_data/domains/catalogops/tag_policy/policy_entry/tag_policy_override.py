"""Tag policy overrides: the record, its validation rules, stores, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.domain.default_domain_checkpoint.domain_claim import (
    DomainClaim,
    classify_domain_claim,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TagPolicyOverrideStatus(StrEnum):
    """Where a tag policy override is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class TagPolicyOverride:
    """One tag policy override, with what the planners need to act on it."""

    code: str
    title: str
    discount: float
    checksum: str
    reviewer: str
    retries: int
    created_at: int
    ends_at: int
    ratio: float
    starts_at: int
    status: TagPolicyOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TagPolicyOverrideStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: TagPolicyOverrideStatus) -> bool:
        match self.status:
            case TagPolicyOverrideStatus.NEW:
                return next_ == TagPolicyOverrideStatus.RUNNING or next_ == TagPolicyOverrideStatus.FAILED
            case TagPolicyOverrideStatus.QUEUED:
                match next_:
                    case TagPolicyOverrideStatus.DONE:
                        return True
                return False
            case TagPolicyOverrideStatus.RUNNING:
                match next_:
                    case TagPolicyOverrideStatus.FAILED:
                        return True
                return False
            case TagPolicyOverrideStatus.DONE:
                return next_ == TagPolicyOverrideStatus.FAILED
        return False

    def move_to(self, next_: TagPolicyOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tag policy override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def effective_total(self) -> float:
        return round(self.discount - float(self.ends_at), 2)

    def copy(self) -> TagPolicyOverride:
        return TagPolicyOverride(
            code=self.code,
            title=self.title,
            discount=self.discount,
            checksum=self.checksum,
            reviewer=self.reviewer,
            retries=self.retries,
            created_at=self.created_at,
            ends_at=self.ends_at,
            ratio=self.ratio,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_tag_policy_override(code: str, title: str) -> TagPolicyOverride:
    """Starts a tag policy override in status new."""
    return TagPolicyOverride(
        code=code,
        title=title,
        discount=0.0,
        checksum="",
        reviewer="",
        retries=0,
        created_at=0,
        ends_at=0,
        ratio=0.0,
        starts_at=0,
        status=TagPolicyOverrideStatus.NEW,
    )


class TagPolicyOverrideRule(Protocol):
    """A rule a tag policy override must pass. Check returns its problems, or none."""

    def check(self, item: TagPolicyOverride) -> list[str]: ...


@dataclass
class TagPolicyOverrideEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: TagPolicyOverride) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class TagPolicyOverrideChecksumLengthRule:
    max_length: int

    def check(self, item: TagPolicyOverride) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TagPolicyOverrideRequiredCodeRule:
    message: str

    def check(self, item: TagPolicyOverride) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TagPolicyOverrideValidator:
    """Runs every rule of a tag policy override."""

    rules: list[TagPolicyOverrideRule]

    def validate(self, item: TagPolicyOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TagPolicyOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TagPolicyOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tag_policy_override_validator() -> TagPolicyOverrideValidator:
    return TagPolicyOverrideValidator(
        rules=[TagPolicyOverrideEndsAtRangeRule(min=120, max=1000), TagPolicyOverrideChecksumLengthRule(max_length=32), TagPolicyOverrideRequiredCodeRule(message="tag policy override needs an entry")],
    )


class TagPolicyOverrideStore(Protocol):
    """Keeps tag policy overrides by code."""

    def find(self, code: str) -> TagPolicyOverride | None: ...

    def save(self, item: TagPolicyOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TagPolicyOverride]: ...


@dataclass
class MemoryTagPolicyOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TagPolicyOverride]
    order: list[str]

    def find(self, code: str) -> TagPolicyOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TagPolicyOverride) -> None:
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

    def list(self) -> list[TagPolicyOverride]:
        out: list[TagPolicyOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tag_policy_override_store() -> TagPolicyOverrideStore:
    return MemoryTagPolicyOverrideStore(items={}, order=[])


@dataclass
class CachedTagPolicyOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTagPolicyOverrideStore
    entries: dict[str, TagPolicyOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TagPolicyOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TagPolicyOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TagPolicyOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TagPolicyOverride]:
        return self.inner.list()


def new_cached_tag_policy_override_store(
    inner: MemoryTagPolicyOverrideStore,
    ttl: int,
    clock: Clock,
) -> TagPolicyOverrideStore:
    return CachedTagPolicyOverrideStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TagPolicyOverrideQuery:
    """Selects tag policy overrides. Empty fields match all."""

    title: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: TagPolicyOverride) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TagPolicyOverride]) -> list[TagPolicyOverride]:
        matched: list[TagPolicyOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tag_policy_overrides(
    store: TagPolicyOverrideStore,
    query: TagPolicyOverrideQuery,
) -> list[TagPolicyOverride]:
    return query.apply(store.list())


class TagPolicyOverrideFactor(Protocol):
    """One step of the tag policy override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TagPolicyOverride, value: float) -> float: ...


@dataclass
class PercentTagPolicyOverrideAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TagPolicyOverride, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TagPolicyOverrideStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: TagPolicyOverride, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class TitleTagPolicyOverrideAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: TagPolicyOverride, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredTagPolicyOverrideAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TagPolicyOverride, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TagPolicyOverrideEngine:
    """Runs the tag policy override steps in order and keeps a trace of each."""

    steps: list[TagPolicyOverrideFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: TagPolicyOverride) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[TagPolicyOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_tag_policy_override_engine() -> TagPolicyOverrideEngine:
    return TagPolicyOverrideEngine(
        steps=[PercentTagPolicyOverrideAdjuster(percent=10.7), TagPolicyOverrideStartsAtOffsetAdjuster(weight=0.09), TitleTagPolicyOverrideAdjuster(factors={"central": 1.05, "retail": 0.91}), TieredTagPolicyOverrideAdjuster(bounds=[252.0, 1240.0, 8168.0, 9661.0], rates=[0.86, 0.97, 0.93, 1.11])],
        trace=[],
        floor=0.5,
        ceiling=34189.5,
    )


@dataclass
class TagPolicyOverrideView:
    """How screens and exports show a tag policy override."""

    code: str
    title: str
    discount: str
    checksum: str
    reviewer: str
    retries_text: str
    created_at_text: str
    ends_at_text: str
    ratio_text: str
    starts_at_text: str
    status_label: str


def to_tag_policy_override_view(item: TagPolicyOverride) -> TagPolicyOverrideView:
    return TagPolicyOverrideView(
        code=item.code,
        title=truncate(item.title, 40),
        discount=format(item.discount, ".2f"),
        checksum=item.checksum,
        reviewer=item.reviewer,
        retries_text=str(item.retries),
        created_at_text=str(item.created_at),
        ends_at_text=str(item.ends_at),
        ratio_text=format(item.ratio, ".2f"),
        starts_at_text=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_tag_policy_override_views(items: list[TagPolicyOverride]) -> list[TagPolicyOverrideView]:
    views: list[TagPolicyOverrideView] = []
    for item in items:
        views.append(to_tag_policy_override_view(item))
    return views


def sum_tag_policy_override_view(view: TagPolicyOverrideView) -> float:
    parsed_discount = float(view.discount)
    parsed_retries = int(view.retries_text)
    parsed_created_at = int(view.created_at_text)
    return parsed_discount + float(parsed_retries) + float(parsed_created_at)


@dataclass
class TagPolicyOverrideReport:
    """Totals of tag policy overrides by title."""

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


def build_tag_policy_override_report(
    title: str,
    items: list[TagPolicyOverride],
    clock: Clock,
) -> TagPolicyOverrideReport:
    groups: dict[str, list[TagPolicyOverride]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TagPolicyOverride] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return TagPolicyOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def tag_policy_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 95666.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 95666.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_tag_policy_override_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_tag_policy_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tag-policy-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_domain_claims_for_override(items: list[DomainClaim]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_tag_policy_overrides_from_claim(items: list[DomainClaim]) -> list[TagPolicyOverride]:
    out: list[TagPolicyOverride] = []
    for item in items:
        derived = new_tag_policy_override(item.code + "-copy", item.label())
        out.append(derived)
    return out


def plan_tag_policy_override(item: TagPolicyOverride) -> str:
    return classify_domain_claim(item.effective_total())
