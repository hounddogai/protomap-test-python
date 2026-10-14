"""Tag policy baselines: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TagPolicyBaselineStatus(StrEnum):
    """Where a tag policy baseline is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class TagPolicyBaseline:
    """A tag policy baseline as the tag policy team keeps it."""

    code: str
    title: str
    retries: int
    notes: str
    feature_name: str
    phone: str
    created_at: int
    partition: str
    region: str
    status: TagPolicyBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TagPolicyBaselineStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: TagPolicyBaselineStatus) -> bool:
        match self.status:
            case TagPolicyBaselineStatus.IDLE:
                match next_:
                    case TagPolicyBaselineStatus.DRAINING:
                        return True
                return False
            case TagPolicyBaselineStatus.WARMING:
                match next_:
                    case TagPolicyBaselineStatus.READY:
                        return True
                return False
            case TagPolicyBaselineStatus.READY:
                return next_ == TagPolicyBaselineStatus.DRAINING or next_ == TagPolicyBaselineStatus.STOPPED
            case TagPolicyBaselineStatus.DRAINING:
                return next_ == TagPolicyBaselineStatus.STOPPED
        return False

    def move_to(self, next_: TagPolicyBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tag policy baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def weighted_value(self) -> float:
        return round(float(self.retries) * float(self.created_at), 2)

    def copy(self) -> TagPolicyBaseline:
        return TagPolicyBaseline(
            code=self.code,
            title=self.title,
            retries=self.retries,
            notes=self.notes,
            feature_name=self.feature_name,
            phone=self.phone,
            created_at=self.created_at,
            partition=self.partition,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_tag_policy_baseline(code: str, title: str) -> TagPolicyBaseline:
    """Starts a tag policy baseline in status idle."""
    return TagPolicyBaseline(
        code=code,
        title=title,
        retries=0,
        notes="",
        feature_name="",
        phone="",
        created_at=0,
        partition="",
        region="",
        status=TagPolicyBaselineStatus.IDLE,
    )


class TagPolicyBaselineRule(Protocol):
    """A rule a tag policy baseline must pass. Check returns its problems, or none."""

    def check(self, item: TagPolicyBaseline) -> list[str]: ...


@dataclass
class TagPolicyBaselineRequiredCodeRule:
    message: str

    def check(self, item: TagPolicyBaseline) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TagPolicyBaselineCodePrefixRule:
    prefix: str

    def check(self, item: TagPolicyBaseline) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TagPolicyBaselineCodeLengthRule:
    max_length: int

    def check(self, item: TagPolicyBaseline) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TagPolicyBaselineTitleLengthRule:
    max_length: int

    def check(self, item: TagPolicyBaseline) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TagPolicyBaselineAllowedPhoneRule:
    allowed: list[str]

    def check(self, item: TagPolicyBaseline) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.phone) in self.allowed:
            return [f"phone {item.phone} is blocked"]
        return []


@dataclass
class TagPolicyBaselineValidator:
    """Runs every rule of a tag policy baseline."""

    rules: list[TagPolicyBaselineRule]

    def validate(self, item: TagPolicyBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TagPolicyBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TagPolicyBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tag_policy_baseline_validator() -> TagPolicyBaselineValidator:
    return TagPolicyBaselineValidator(
        rules=[TagPolicyBaselineRequiredCodeRule(message="tag policy baseline needs an entry"), TagPolicyBaselineCodePrefixRule(prefix="ACM"), TagPolicyBaselineCodeLengthRule(max_length=16), TagPolicyBaselineTitleLengthRule(max_length=86400), TagPolicyBaselineAllowedPhoneRule(allowed=["rolling", "batched"])],
    )


class TagPolicyBaselineStore(Protocol):
    """Keeps tag policy baselines by code."""

    def find(self, code: str) -> TagPolicyBaseline | None: ...

    def save(self, item: TagPolicyBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TagPolicyBaseline]: ...


@dataclass
class MemoryTagPolicyBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TagPolicyBaseline]
    order: list[str]

    def find(self, code: str) -> TagPolicyBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TagPolicyBaseline) -> None:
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

    def list(self) -> list[TagPolicyBaseline]:
        out: list[TagPolicyBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tag_policy_baseline_store() -> TagPolicyBaselineStore:
    return MemoryTagPolicyBaselineStore(items={}, order=[])


@dataclass
class CachedTagPolicyBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTagPolicyBaselineStore
    entries: dict[str, TagPolicyBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TagPolicyBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TagPolicyBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TagPolicyBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TagPolicyBaseline]:
        return self.inner.list()


def new_cached_tag_policy_baseline_store(
    inner: MemoryTagPolicyBaselineStore,
    ttl: int,
    clock: Clock,
) -> TagPolicyBaselineStore:
    return CachedTagPolicyBaselineStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TagPolicyBaselineQuery:
    """Selects tag policy baselines. Empty fields match all."""

    region: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: TagPolicyBaseline) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TagPolicyBaseline]) -> list[TagPolicyBaseline]:
        matched: list[TagPolicyBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tag_policy_baselines(
    store: TagPolicyBaselineStore,
    query: TagPolicyBaselineQuery,
) -> list[TagPolicyBaseline]:
    return query.apply(store.list())


class TagPolicyBaselineFactor(Protocol):
    """One step of the tag policy baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TagPolicyBaseline, value: float) -> float: ...


@dataclass
class MinimumTagPolicyBaselineAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TagPolicyBaseline, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RegionTagPolicyBaselineAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: TagPolicyBaseline, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedTagPolicyBaselineAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TagPolicyBaseline, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingTagPolicyBaselineAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TagPolicyBaseline, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TagPolicyBaselineEngine:
    """Runs the tag policy baseline steps in order and keeps a trace of each."""

    steps: list[TagPolicyBaselineFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TagPolicyBaseline) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TagPolicyBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_tag_policy_baseline_engine(flags: Registry) -> TagPolicyBaselineEngine:
    return TagPolicyBaselineEngine(
        steps=[MinimumTagPolicyBaselineAdjuster(minimum=37.2), RegionTagPolicyBaselineAdjuster(factors={"west": 0.9}), FlaggedTagPolicyBaselineAdjuster(flags=flags, flag="tag-policy-baseline-global", percent=7.9), RoundingTagPolicyBaselineAdjuster(step=0.05)],
        trace=[],
        floor=3.9,
        ceiling=28600.8,
    )


@dataclass
class TagPolicyBaselineView:
    """How screens and exports show a tag policy baseline."""

    code_text: str
    title: str
    retries: str
    notes_text: str
    feature_name_text: str
    phone_text: str
    created_at_text: str
    partition_text: str
    region: str
    status_label: str


def to_tag_policy_baseline_view(item: TagPolicyBaseline) -> TagPolicyBaselineView:
    return TagPolicyBaselineView(
        code_text=item.code,
        title=item.title,
        retries=str(item.retries),
        notes_text=item.notes,
        feature_name_text=truncate(item.feature_name, 40),
        phone_text=item.phone,
        created_at_text=str(item.created_at),
        partition_text=item.partition,
        region=item.region,
        status_label=f"{item.status}".upper(),
    )


def to_tag_policy_baseline_views(items: list[TagPolicyBaseline]) -> list[TagPolicyBaselineView]:
    views: list[TagPolicyBaselineView] = []
    for item in items:
        views.append(to_tag_policy_baseline_view(item))
    return views


def sum_tag_policy_baseline_view(view: TagPolicyBaselineView) -> float:
    parsed_retries = int(view.retries)
    parsed_created_at = int(view.created_at_text)
    return float(parsed_retries) + float(parsed_created_at)


@dataclass
class TagPolicyBaselineReport:
    """Totals of tag policy baselines by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_tag_policy_baseline_report(
    title: str,
    items: list[TagPolicyBaseline],
    clock: Clock,
) -> TagPolicyBaselineReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_value()
        counts[key] = counts.get(key, 0) + 1
    return TagPolicyBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TagPolicyBaselineCoordinator:
    """Moves tag policy baselines through their life cycle and keeps a journal of what it did."""

    store: TagPolicyBaselineStore
    validator: TagPolicyBaselineValidator
    clock: Clock
    journal: list[str]
    engine: TagPolicyBaselineEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(TagPolicyBaselineStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TagPolicyBaselineStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy baseline {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_tag_policy_baseline_coordinator(
    store: TagPolicyBaselineStore,
    clock: Clock,
    flags: Registry,
) -> TagPolicyBaselineCoordinator:
    return TagPolicyBaselineCoordinator(
        store=store,
        validator=default_tag_policy_baseline_validator(),
        clock=clock,
        journal=[],
        engine=default_tag_policy_baseline_engine(flags),
    )


def classify_tag_policy_baseline(score: float) -> str:
    """Names the band a tag policy baseline score falls in."""
    if score < 12.2:
        return "elevated"
    if score < 13.4:
        return "watch"
    if score < 17.6:
        return "minimal"
    if score < 62.9:
        return "ok"
    return "high"


def tag_policy_baseline_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def tag_policy_baseline_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.29
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_tag_policy_baseline_code(code: str) -> str:
    """Puts a tag policy baseline code in its canonical TPB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TPB-"):
        return clean
    return f"TPB-{clean.replace(' ', '-')}"
