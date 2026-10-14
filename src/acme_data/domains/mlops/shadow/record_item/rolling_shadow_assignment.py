"""Rolling shadow assignments: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.feature_view.global_view_quota.pending_feature_view_record import (
    classify_pending_feature_view_record,
)
from acme_data.domains.mlops.feature_view.global_view_quota.tiered_feature_view_quota import TieredFeatureViewQuota
from acme_data.domains.mlops.shadow.override_item.shadow_draft import ShadowDraft, shadow_draft_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize


class RollingShadowAssignmentStatus(StrEnum):
    """Where a rolling shadow assignment is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RollingShadowAssignment:
    """The record of a rolling shadow assignment and its current status."""

    code: str
    name: str
    summary: str
    currency: str
    category: str
    batch_size: int
    tags: list[str]
    description: str
    cost: float
    bytes_scanned: int
    status: RollingShadowAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingShadowAssignmentStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RollingShadowAssignmentStatus) -> bool:
        match self.status:
            case RollingShadowAssignmentStatus.PROPOSED:
                return next_ == RollingShadowAssignmentStatus.REJECTED or next_ == RollingShadowAssignmentStatus.WITHDRAWN
            case RollingShadowAssignmentStatus.APPROVED:
                return next_ == RollingShadowAssignmentStatus.WITHDRAWN
            case RollingShadowAssignmentStatus.REJECTED:
                match next_:
                    case RollingShadowAssignmentStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: RollingShadowAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling shadow assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'rolling shadow assignment'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_value(self) -> float:
        return round(self.cost * float(self.bytes_scanned), 2)

    def copy(self) -> RollingShadowAssignment:
        return RollingShadowAssignment(
            code=self.code,
            name=self.name,
            summary=self.summary,
            currency=self.currency,
            category=self.category,
            batch_size=self.batch_size,
            tags=self.tags,
            description=self.description,
            cost=self.cost,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_rolling_shadow_assignment(code: str, name: str) -> RollingShadowAssignment:
    """Starts a rolling shadow assignment in status proposed."""
    return RollingShadowAssignment(
        code=code,
        name=name,
        summary="",
        currency="",
        category="",
        batch_size=0,
        tags=[],
        description="",
        cost=0.0,
        bytes_scanned=0,
        status=RollingShadowAssignmentStatus.PROPOSED,
    )


class RollingShadowAssignmentRule(Protocol):
    """A rule a rolling shadow assignment must pass. Check returns its problems, or none."""

    def check(self, item: RollingShadowAssignment) -> list[str]: ...


@dataclass
class RollingShadowAssignmentCodeLengthRule:
    max_length: int

    def check(self, item: RollingShadowAssignment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingShadowAssignmentBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: RollingShadowAssignment) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class RollingShadowAssignmentTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: RollingShadowAssignment) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class RollingShadowAssignmentAllowedCategoryRule:
    allowed: list[str]

    def check(self, item: RollingShadowAssignment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.category) in self.allowed:
            return [f"category {item.category} is expired"]
        return []


@dataclass
class RollingShadowAssignmentCostRangeRule:
    min: float
    max: float

    def check(self, item: RollingShadowAssignment) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class RollingShadowAssignmentValidator:
    """Runs every rule of a rolling shadow assignment."""

    rules: list[RollingShadowAssignmentRule]

    def validate(self, item: RollingShadowAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingShadowAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingShadowAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_shadow_assignment_validator() -> RollingShadowAssignmentValidator:
    return RollingShadowAssignmentValidator(
        rules=[RollingShadowAssignmentCodeLengthRule(max_length=64), RollingShadowAssignmentBatchSizeRangeRule(min=64, max=3600), RollingShadowAssignmentTagsLimitRule(max_count=80, banned=["global", "seasonal"]), RollingShadowAssignmentAllowedCategoryRule(allowed=["legacy", "seasonal", "regional"]), RollingShadowAssignmentCostRangeRule(min=8.2, max=3799.4)],
    )


class RollingShadowAssignmentStore(Protocol):
    """Keeps rolling shadow assignments by code."""

    def find(self, code: str) -> RollingShadowAssignment | None: ...

    def save(self, item: RollingShadowAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingShadowAssignment]: ...


@dataclass
class MemoryRollingShadowAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingShadowAssignment]
    order: list[str]

    def find(self, code: str) -> RollingShadowAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingShadowAssignment) -> None:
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

    def list(self) -> list[RollingShadowAssignment]:
        out: list[RollingShadowAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_shadow_assignment_store() -> RollingShadowAssignmentStore:
    return MemoryRollingShadowAssignmentStore(items={}, order=[])


@dataclass
class CachedRollingShadowAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingShadowAssignmentStore
    entries: dict[str, RollingShadowAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingShadowAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingShadowAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingShadowAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingShadowAssignment]:
        return self.inner.list()


def new_cached_rolling_shadow_assignment_store(
    inner: MemoryRollingShadowAssignmentStore,
    ttl: int,
    clock: Clock,
) -> RollingShadowAssignmentStore:
    return CachedRollingShadowAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingShadowAssignmentQuery:
    """Selects rolling shadow assignments. Empty fields match all."""

    category: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingShadowAssignment) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingShadowAssignment]) -> list[RollingShadowAssignment]:
        matched: list[RollingShadowAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_shadow_assignments(
    store: RollingShadowAssignmentStore,
    query: RollingShadowAssignmentQuery,
) -> list[RollingShadowAssignment]:
    return query.apply(store.list())


class RollingShadowAssignmentModifier(Protocol):
    """One step of the rolling shadow assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingShadowAssignment, value: float) -> float: ...


@dataclass
class CapRollingShadowAssignmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingShadowAssignment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CategoryRollingShadowAssignmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: RollingShadowAssignment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedRollingShadowAssignmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingShadowAssignment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentRollingShadowAssignmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingShadowAssignment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumRollingShadowAssignmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingShadowAssignment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RollingShadowAssignmentEngine:
    """Runs the rolling shadow assignment steps in order and keeps a trace of each."""

    steps: list[RollingShadowAssignmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RollingShadowAssignment) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingShadowAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_rolling_shadow_assignment_engine(flags: Registry) -> RollingShadowAssignmentEngine:
    return RollingShadowAssignmentEngine(
        steps=[CapRollingShadowAssignmentAdjuster(cap=30855.0), CategoryRollingShadowAssignmentAdjuster(factors={"south": 1.28}), FlaggedRollingShadowAssignmentAdjuster(flags=flags, flag="rolling-shadow-assignment-rolling", percent=-9.8), PercentRollingShadowAssignmentAdjuster(percent=3.5), MinimumRollingShadowAssignmentAdjuster(minimum=42.9)],
        trace=[],
        floor=0.6,
        ceiling=94289.9,
    )


@dataclass
class RollingShadowAssignmentView:
    """How screens and exports show a rolling shadow assignment."""

    code: str
    name_text: str
    summary_text: str
    currency: str
    category_text: str
    batch_size: str
    description_text: str
    cost: str
    bytes_scanned: str
    status_label: str


def to_rolling_shadow_assignment_view(item: RollingShadowAssignment) -> RollingShadowAssignmentView:
    return RollingShadowAssignmentView(
        code=item.code,
        name_text=item.name,
        summary_text=item.summary,
        currency=item.currency,
        category_text=item.category,
        batch_size=str(item.batch_size),
        description_text=item.description,
        cost=format(item.cost, ".2f"),
        bytes_scanned=str(item.bytes_scanned),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_shadow_assignment_views(items: list[RollingShadowAssignment]) -> list[RollingShadowAssignmentView]:
    views: list[RollingShadowAssignmentView] = []
    for item in items:
        views.append(to_rolling_shadow_assignment_view(item))
    return views


def sum_rolling_shadow_assignment_view(view: RollingShadowAssignmentView) -> float:
    parsed_batch_size = int(view.batch_size)
    parsed_cost = float(view.cost)
    parsed_bytes_scanned = int(view.bytes_scanned)
    return float(parsed_batch_size) + parsed_cost + float(parsed_bytes_scanned)


@dataclass
class RollingShadowAssignmentDesk:
    """Moves rolling shadow assignments through their life cycle and keeps a journal of what it did."""

    store: RollingShadowAssignmentStore
    validator: RollingShadowAssignmentValidator
    clock: Clock
    journal: list[str]
    engine: RollingShadowAssignmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling shadow assignment {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingShadowAssignmentStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling shadow assignment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingShadowAssignmentStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling shadow assignment {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_rolling_shadow_assignment_desk(
    store: RollingShadowAssignmentStore,
    clock: Clock,
    flags: Registry,
) -> RollingShadowAssignmentDesk:
    return RollingShadowAssignmentDesk(
        store=store,
        validator=default_rolling_shadow_assignment_validator(),
        clock=clock,
        journal=[],
        engine=default_rolling_shadow_assignment_engine(flags),
    )


def normalize_rolling_shadow_assignment_code(code: str) -> str:
    """Puts a rolling shadow assignment code in its canonical RSA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RSA-"):
        return clean
    return f"RSA-{clean.replace(' ', '-')}"


def merge_rolling_shadow_assignment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def rolling_shadow_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.42
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_tiered_feature_view_quotas_for_assignment(items: list[TieredFeatureViewQuota]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_rolling_shadow_assignments_from_quota(
    items: list[TieredFeatureViewQuota],
) -> list[RollingShadowAssignment]:
    out: list[RollingShadowAssignment] = []
    for item in items:
        derived = new_rolling_shadow_assignment(item.code + "-copy", item.label())
        out.append(derived)
    return out


def split_rolling_shadow_assignment(item: RollingShadowAssignment) -> str:
    return classify_pending_feature_view_record(item.adjusted_value())


def summarize_shadow_drafts_for_assignment(items: list[ShadowDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_rolling_shadow_assignments_from_draft(items: list[ShadowDraft]) -> list[RollingShadowAssignment]:
    out: list[RollingShadowAssignment] = []
    for item in items:
        derived = new_rolling_shadow_assignment(item.code + "-copy", item.label())
        out.append(derived)
    return out


def estimate_rolling_shadow_assignment(item: RollingShadowAssignment) -> str:
    return shadow_draft_bucket(item.adjusted_value())
