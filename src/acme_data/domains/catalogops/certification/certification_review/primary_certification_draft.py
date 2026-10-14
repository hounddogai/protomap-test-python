"""Primary certification drafts: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class PrimaryCertificationDraftStatus(StrEnum):
    """Where a primary certification draft is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PrimaryCertificationDraft:
    """A primary certification draft as the certification team keeps it."""

    code: str
    label: str
    cost: float
    region: str
    batch_size: int
    contact_email: str
    status: PrimaryCertificationDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryCertificationDraftStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PrimaryCertificationDraftStatus) -> bool:
        match self.status:
            case PrimaryCertificationDraftStatus.OPEN:
                return next_ == PrimaryCertificationDraftStatus.IN_REVIEW or next_ == PrimaryCertificationDraftStatus.ARCHIVED
            case PrimaryCertificationDraftStatus.IN_REVIEW:
                return next_ == PrimaryCertificationDraftStatus.REOPENED or next_ == PrimaryCertificationDraftStatus.ARCHIVED
            case PrimaryCertificationDraftStatus.RESOLVED:
                match next_:
                    case PrimaryCertificationDraftStatus.REOPENED | PrimaryCertificationDraftStatus.ARCHIVED:
                        return True
                return False
            case PrimaryCertificationDraftStatus.REOPENED:
                match next_:
                    case PrimaryCertificationDraftStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryCertificationDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary certification draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'primary certification draft'} {self.code}"

    def adjusted_value(self) -> float:
        return round(float(self.batch_size) * self.cost, 2)

    def copy(self) -> PrimaryCertificationDraft:
        return PrimaryCertificationDraft(
            code=self.code,
            label=self.label,
            cost=self.cost,
            region=self.region,
            batch_size=self.batch_size,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_primary_certification_draft(code: str, label: str) -> PrimaryCertificationDraft:
    """Starts a primary certification draft in status open."""
    return PrimaryCertificationDraft(
        code=code,
        label=label,
        cost=0.0,
        region="",
        batch_size=0,
        contact_email="",
        status=PrimaryCertificationDraftStatus.OPEN,
    )


class PrimaryCertificationDraftRule(Protocol):
    """A rule a primary certification draft must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryCertificationDraft) -> list[str]: ...


@dataclass
class PrimaryCertificationDraftLabelLengthRule:
    max_length: int

    def check(self, item: PrimaryCertificationDraft) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryCertificationDraftRequiredRegionRule:
    message: str

    def check(self, item: PrimaryCertificationDraft) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryCertificationDraftRequiredCodeRule:
    message: str

    def check(self, item: PrimaryCertificationDraft) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryCertificationDraftValidator:
    """Runs every rule of a primary certification draft."""

    rules: list[PrimaryCertificationDraftRule]

    def validate(self, item: PrimaryCertificationDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryCertificationDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryCertificationDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_certification_draft_validator() -> PrimaryCertificationDraftValidator:
    return PrimaryCertificationDraftValidator(
        rules=[PrimaryCertificationDraftLabelLengthRule(max_length=80), PrimaryCertificationDraftRequiredRegionRule(message="primary certification draft needs a value"), PrimaryCertificationDraftRequiredCodeRule(message="primary certification draft needs this field")],
    )


class PrimaryCertificationDraftStore(Protocol):
    """Keeps primary certification drafts by code."""

    def find(self, code: str) -> PrimaryCertificationDraft | None: ...

    def save(self, item: PrimaryCertificationDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryCertificationDraft]: ...


@dataclass
class MemoryPrimaryCertificationDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryCertificationDraft]
    order: list[str]

    def find(self, code: str) -> PrimaryCertificationDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryCertificationDraft) -> None:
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

    def list(self) -> list[PrimaryCertificationDraft]:
        out: list[PrimaryCertificationDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_certification_draft_store() -> PrimaryCertificationDraftStore:
    return MemoryPrimaryCertificationDraftStore(items={}, order=[])


@dataclass
class CachedPrimaryCertificationDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryCertificationDraftStore
    entries: dict[str, PrimaryCertificationDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryCertificationDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryCertificationDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryCertificationDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryCertificationDraft]:
        return self.inner.list()


def new_cached_primary_certification_draft_store(
    inner: MemoryPrimaryCertificationDraftStore,
    ttl: int,
    clock: Clock,
) -> PrimaryCertificationDraftStore:
    return CachedPrimaryCertificationDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryCertificationDraftQuery:
    """Selects primary certification drafts. Empty fields match all."""

    region: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryCertificationDraft) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryCertificationDraft]) -> list[PrimaryCertificationDraft]:
        matched: list[PrimaryCertificationDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_certification_drafts(
    store: PrimaryCertificationDraftStore,
    query: PrimaryCertificationDraftQuery,
) -> list[PrimaryCertificationDraft]:
    return query.apply(store.list())


class PrimaryCertificationDraftModifier(Protocol):
    """One step of the primary certification draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryCertificationDraft, value: float) -> float: ...


@dataclass
class RoundingPrimaryCertificationDraftAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryCertificationDraft, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PrimaryCertificationDraftCostOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus cost times {self.weight}"

    def adjust(self, item: PrimaryCertificationDraft, value: float) -> float:
        return value + item.cost * self.weight


@dataclass
class CapPrimaryCertificationDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryCertificationDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumPrimaryCertificationDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryCertificationDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredPrimaryCertificationDraftAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryCertificationDraft, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentPrimaryCertificationDraftAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryCertificationDraft, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PrimaryCertificationDraftEngine:
    """Runs the primary certification draft steps in order and keeps a trace of each."""

    steps: list[PrimaryCertificationDraftModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PrimaryCertificationDraft) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryCertificationDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_primary_certification_draft_engine() -> PrimaryCertificationDraftEngine:
    return PrimaryCertificationDraftEngine(
        steps=[RoundingPrimaryCertificationDraftAdjuster(step=5.0), PrimaryCertificationDraftCostOffsetAdjuster(weight=0.66), CapPrimaryCertificationDraftAdjuster(cap=27539.0), MinimumPrimaryCertificationDraftAdjuster(minimum=14.4), TieredPrimaryCertificationDraftAdjuster(bounds=[491.0, 4925.0], rates=[1.14, 1.04]), PercentPrimaryCertificationDraftAdjuster(percent=14.9)],
        trace=[],
        floor=1.6,
        ceiling=27934.3,
    )


@dataclass
class PrimaryCertificationDraftView:
    """How screens and exports show a primary certification draft."""

    code: str
    label: str
    cost: str
    region: str
    batch_size_text: str
    contact_email_text: str
    status_label: str


def to_primary_certification_draft_view(item: PrimaryCertificationDraft) -> PrimaryCertificationDraftView:
    return PrimaryCertificationDraftView(
        code=item.code,
        label=truncate(item.label, 40),
        cost=format(item.cost, ".2f"),
        region=truncate(item.region, 64),
        batch_size_text=str(item.batch_size),
        contact_email_text=truncate(item.contact_email, 40),
        status_label=f"{item.status}".upper(),
    )


def to_primary_certification_draft_views(
    items: list[PrimaryCertificationDraft],
) -> list[PrimaryCertificationDraftView]:
    views: list[PrimaryCertificationDraftView] = []
    for item in items:
        views.append(to_primary_certification_draft_view(item))
    return views


def sum_primary_certification_draft_view(view: PrimaryCertificationDraftView) -> float:
    parsed_cost = float(view.cost)
    parsed_batch_size = int(view.batch_size_text)
    return parsed_cost + float(parsed_batch_size)


def merge_primary_certification_draft_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def primary_certification_draft_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def primary_certification_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.67
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_primary_certification_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-certification-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
