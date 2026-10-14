"""Tag policy segments: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TagPolicySegmentStatus(StrEnum):
    """Where a tag policy segment is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class TagPolicySegment:
    """A tag policy segment as the tag policy team keeps it."""

    code: str
    label: str
    owner_id: str
    minimum: float
    budget: float
    window_days: int
    amount: float
    currency: str
    schema_version: int
    status: TagPolicySegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TagPolicySegmentStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: TagPolicySegmentStatus) -> bool:
        match self.status:
            case TagPolicySegmentStatus.OPEN:
                return next_ == TagPolicySegmentStatus.REOPENED or next_ == TagPolicySegmentStatus.ARCHIVED
            case TagPolicySegmentStatus.IN_REVIEW:
                match next_:
                    case TagPolicySegmentStatus.ARCHIVED:
                        return True
                return False
            case TagPolicySegmentStatus.RESOLVED:
                match next_:
                    case TagPolicySegmentStatus.ARCHIVED:
                        return True
                return False
            case TagPolicySegmentStatus.REOPENED:
                match next_:
                    case TagPolicySegmentStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: TagPolicySegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tag policy segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_total(self) -> float:
        return round(float(self.window_days) * self.minimum, 2)

    def copy(self) -> TagPolicySegment:
        return TagPolicySegment(
            code=self.code,
            label=self.label,
            owner_id=self.owner_id,
            minimum=self.minimum,
            budget=self.budget,
            window_days=self.window_days,
            amount=self.amount,
            currency=self.currency,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_tag_policy_segment(code: str, label: str) -> TagPolicySegment:
    """Starts a tag policy segment in status open."""
    return TagPolicySegment(
        code=code,
        label=label,
        owner_id="",
        minimum=0.0,
        budget=0.0,
        window_days=0,
        amount=0.0,
        currency="",
        schema_version=0,
        status=TagPolicySegmentStatus.OPEN,
    )


class TagPolicySegmentRule(Protocol):
    """A rule a tag policy segment must pass. Check returns its problems, or none."""

    def check(self, item: TagPolicySegment) -> list[str]: ...


@dataclass
class TagPolicySegmentAllowedLabelRule:
    allowed: list[str]

    def check(self, item: TagPolicySegment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is not allowed"]
        return []


@dataclass
class TagPolicySegmentCurrencyLengthRule:
    max_length: int

    def check(self, item: TagPolicySegment) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TagPolicySegmentCodeLengthRule:
    max_length: int

    def check(self, item: TagPolicySegment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TagPolicySegmentCodePrefixRule:
    prefix: str

    def check(self, item: TagPolicySegment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TagPolicySegmentValidator:
    """Runs every rule of a tag policy segment."""

    rules: list[TagPolicySegmentRule]

    def validate(self, item: TagPolicySegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TagPolicySegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TagPolicySegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tag_policy_segment_validator() -> TagPolicySegmentValidator:
    return TagPolicySegmentValidator(
        rules=[TagPolicySegmentAllowedLabelRule(allowed=["default", "legacy", "lenient"]), TagPolicySegmentCurrencyLengthRule(max_length=120), TagPolicySegmentCodeLengthRule(max_length=255), TagPolicySegmentCodePrefixRule(prefix="Q")],
    )


class TagPolicySegmentStore(Protocol):
    """Keeps tag policy segments by code."""

    def find(self, code: str) -> TagPolicySegment | None: ...

    def save(self, item: TagPolicySegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TagPolicySegment]: ...


@dataclass
class MemoryTagPolicySegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TagPolicySegment]
    order: list[str]

    def find(self, code: str) -> TagPolicySegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TagPolicySegment) -> None:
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

    def list(self) -> list[TagPolicySegment]:
        out: list[TagPolicySegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tag_policy_segment_store() -> TagPolicySegmentStore:
    return MemoryTagPolicySegmentStore(items={}, order=[])


@dataclass
class CachedTagPolicySegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTagPolicySegmentStore
    entries: dict[str, TagPolicySegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TagPolicySegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TagPolicySegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TagPolicySegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TagPolicySegment]:
        return self.inner.list()


def new_cached_tag_policy_segment_store(
    inner: MemoryTagPolicySegmentStore,
    ttl: int,
    clock: Clock,
) -> TagPolicySegmentStore:
    return CachedTagPolicySegmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TagPolicySegmentQuery:
    """Selects tag policy segments. Empty fields match all."""

    label: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: TagPolicySegment) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TagPolicySegment]) -> list[TagPolicySegment]:
        matched: list[TagPolicySegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tag_policy_segments(store: TagPolicySegmentStore, query: TagPolicySegmentQuery) -> list[TagPolicySegment]:
    return query.apply(store.list())


class TagPolicySegmentStep(Protocol):
    """One step of the tag policy segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TagPolicySegment, value: float) -> float: ...


@dataclass
class RoundingTagPolicySegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TagPolicySegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapTagPolicySegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TagPolicySegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LabelTagPolicySegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: TagPolicySegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TagPolicySegmentSchemaVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus schema version times {self.weight}"

    def adjust(self, item: TagPolicySegment, value: float) -> float:
        return value + float(item.schema_version) * self.weight


@dataclass
class TagPolicySegmentEngine:
    """Runs the tag policy segment steps in order and keeps a trace of each."""

    steps: list[TagPolicySegmentStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: TagPolicySegment) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TagPolicySegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_tag_policy_segment_engine() -> TagPolicySegmentEngine:
    return TagPolicySegmentEngine(
        steps=[RoundingTagPolicySegmentAdjuster(step=0.05), CapTagPolicySegmentAdjuster(cap=30291.0), LabelTagPolicySegmentAdjuster(factors={"retail": 0.73, "north": 0.93, "central": 0.86}), TagPolicySegmentSchemaVersionOffsetAdjuster(weight=0.41)],
        trace=[],
        floor=4.6,
        ceiling=75961.3,
    )


@dataclass
class TagPolicySegmentView:
    """How screens and exports show a tag policy segment."""

    code: str
    label: str
    owner_id: str
    minimum: str
    budget: str
    window_days: str
    amount: str
    currency: str
    schema_version_text: str
    status_label: str


def to_tag_policy_segment_view(item: TagPolicySegment) -> TagPolicySegmentView:
    return TagPolicySegmentView(
        code=truncate(item.code, 80),
        label=truncate(item.label, 80),
        owner_id=truncate(item.owner_id, 120),
        minimum=format(item.minimum, ".2f"),
        budget=format(item.budget, ".2f"),
        window_days=str(item.window_days),
        amount=format(item.amount, ".2f"),
        currency=truncate(item.currency, 120),
        schema_version_text=str(item.schema_version),
        status_label=f"{item.status}".upper(),
    )


def to_tag_policy_segment_views(items: list[TagPolicySegment]) -> list[TagPolicySegmentView]:
    views: list[TagPolicySegmentView] = []
    for item in items:
        views.append(to_tag_policy_segment_view(item))
    return views


def sum_tag_policy_segment_view(view: TagPolicySegmentView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_budget = float(view.budget)
    parsed_window_days = int(view.window_days)
    return parsed_minimum + parsed_budget + float(parsed_window_days)


@dataclass
class TagPolicySegmentReport:
    """Totals of tag policy segments by label."""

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


def build_tag_policy_segment_report(
    title: str,
    items: list[TagPolicySegment],
    clock: Clock,
) -> TagPolicySegmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return TagPolicySegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TagPolicySegmentCoordinator:
    """Moves tag policy segments through their life cycle and keeps a journal of what it did."""

    store: TagPolicySegmentStore
    validator: TagPolicySegmentValidator
    clock: Clock
    journal: list[str]
    engine: TagPolicySegmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(TagPolicySegmentStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TagPolicySegmentStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy segment {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_tag_policy_segment_coordinator(store: TagPolicySegmentStore, clock: Clock) -> TagPolicySegmentCoordinator:
    return TagPolicySegmentCoordinator(
        store=store,
        validator=default_tag_policy_segment_validator(),
        clock=clock,
        journal=[],
        engine=default_tag_policy_segment_engine(),
    )


def probe_tag_policy_segment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tag-policy-segment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_tag_policy_segment_code(code: str) -> str:
    """Puts a tag policy segment code in its canonical TPS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TPS-"):
        return clean
    return f"TPS-{clean.replace(' ', '-')}"
