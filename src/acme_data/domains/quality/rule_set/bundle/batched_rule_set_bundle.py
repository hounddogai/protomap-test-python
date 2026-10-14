"""Batched rule set bundles: the record, its validation rules, stores, calculation, views, reports, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.quarantine.score.primary_quarantine_mapping import PrimaryQuarantineMapping
from acme_data.domains.quality.quarantine.score.scheduled_quarantine_rule import classify_scheduled_quarantine_rule
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BatchedRuleSetBundleStatus(StrEnum):
    """Where a batched rule set bundle is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class BatchedRuleSetBundle:
    """One batched rule set bundle, with what the planners need to act on it."""

    code: str
    name: str
    owner_id: str
    reviewer: str
    contact_email: str
    phone: str
    quantity: int
    status: BatchedRuleSetBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedRuleSetBundleStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: BatchedRuleSetBundleStatus) -> bool:
        match self.status:
            case BatchedRuleSetBundleStatus.DRAFT:
                match next_:
                    case BatchedRuleSetBundleStatus.PENDING | BatchedRuleSetBundleStatus.ACTIVE:
                        return True
                return False
            case BatchedRuleSetBundleStatus.PENDING:
                return next_ == BatchedRuleSetBundleStatus.SUSPENDED
            case BatchedRuleSetBundleStatus.ACTIVE:
                return next_ == BatchedRuleSetBundleStatus.SUSPENDED or next_ == BatchedRuleSetBundleStatus.CLOSED
            case BatchedRuleSetBundleStatus.SUSPENDED:
                match next_:
                    case BatchedRuleSetBundleStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedRuleSetBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched rule set bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> BatchedRuleSetBundle:
        return BatchedRuleSetBundle(
            code=self.code,
            name=self.name,
            owner_id=self.owner_id,
            reviewer=self.reviewer,
            contact_email=self.contact_email,
            phone=self.phone,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_batched_rule_set_bundle(code: str, name: str) -> BatchedRuleSetBundle:
    """Starts a batched rule set bundle in status draft."""
    return BatchedRuleSetBundle(
        code=code,
        name=name,
        owner_id="",
        reviewer="",
        contact_email="",
        phone="",
        quantity=0,
        status=BatchedRuleSetBundleStatus.DRAFT,
    )


class BatchedRuleSetBundleRule(Protocol):
    """A rule a batched rule set bundle must pass. Check returns its problems, or none."""

    def check(self, item: BatchedRuleSetBundle) -> list[str]: ...


@dataclass
class BatchedRuleSetBundleRequiredReviewerRule:
    message: str

    def check(self, item: BatchedRuleSetBundle) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedRuleSetBundleOwnerIdLengthRule:
    max_length: int

    def check(self, item: BatchedRuleSetBundle) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedRuleSetBundleRequiredNameRule:
    message: str

    def check(self, item: BatchedRuleSetBundle) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedRuleSetBundleQuantityRangeRule:
    min: int
    max: int

    def check(self, item: BatchedRuleSetBundle) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedRuleSetBundleCodePrefixRule:
    prefix: str

    def check(self, item: BatchedRuleSetBundle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedRuleSetBundleAllowedNameRule:
    allowed: list[str]

    def check(self, item: BatchedRuleSetBundle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is duplicated"]
        return []


@dataclass
class BatchedRuleSetBundleValidator:
    """Runs every rule of a batched rule set bundle."""

    rules: list[BatchedRuleSetBundleRule]

    def validate(self, item: BatchedRuleSetBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedRuleSetBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedRuleSetBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_rule_set_bundle_validator() -> BatchedRuleSetBundleValidator:
    return BatchedRuleSetBundleValidator(
        rules=[BatchedRuleSetBundleRequiredReviewerRule(message="batched rule set bundle needs this field"), BatchedRuleSetBundleOwnerIdLengthRule(max_length=80), BatchedRuleSetBundleRequiredNameRule(message="batched rule set bundle needs an entry"), BatchedRuleSetBundleQuantityRangeRule(min=32, max=80), BatchedRuleSetBundleCodePrefixRule(prefix="ACM"), BatchedRuleSetBundleAllowedNameRule(allowed=["pending"])],
    )


class BatchedRuleSetBundleStore(Protocol):
    """Keeps batched rule set bundles by code."""

    def find(self, code: str) -> BatchedRuleSetBundle | None: ...

    def save(self, item: BatchedRuleSetBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedRuleSetBundle]: ...


@dataclass
class MemoryBatchedRuleSetBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedRuleSetBundle]
    order: list[str]

    def find(self, code: str) -> BatchedRuleSetBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedRuleSetBundle) -> None:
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

    def list(self) -> list[BatchedRuleSetBundle]:
        out: list[BatchedRuleSetBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_rule_set_bundle_store() -> BatchedRuleSetBundleStore:
    return MemoryBatchedRuleSetBundleStore(items={}, order=[])


@dataclass
class CachedBatchedRuleSetBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedRuleSetBundleStore
    entries: dict[str, BatchedRuleSetBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedRuleSetBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedRuleSetBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedRuleSetBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedRuleSetBundle]:
        return self.inner.list()


def new_cached_batched_rule_set_bundle_store(
    inner: MemoryBatchedRuleSetBundleStore,
    ttl: int,
    clock: Clock,
) -> BatchedRuleSetBundleStore:
    return CachedBatchedRuleSetBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedRuleSetBundleQuery:
    """Selects batched rule set bundles. Empty fields match all."""

    name: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedRuleSetBundle) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedRuleSetBundle]) -> list[BatchedRuleSetBundle]:
        matched: list[BatchedRuleSetBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_rule_set_bundles(
    store: BatchedRuleSetBundleStore,
    query: BatchedRuleSetBundleQuery,
) -> list[BatchedRuleSetBundle]:
    return query.apply(store.list())


class BatchedRuleSetBundleAdjuster(Protocol):
    """One step of the batched rule set bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedRuleSetBundle, value: float) -> float: ...


@dataclass
class CapBatchedRuleSetBundleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedRuleSetBundle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumBatchedRuleSetBundleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedRuleSetBundle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentBatchedRuleSetBundleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedRuleSetBundle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingBatchedRuleSetBundleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedRuleSetBundle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class BatchedRuleSetBundleEngine:
    """Runs the batched rule set bundle steps in order and keeps a trace of each."""

    steps: list[BatchedRuleSetBundleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: BatchedRuleSetBundle) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[BatchedRuleSetBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_batched_rule_set_bundle_engine() -> BatchedRuleSetBundleEngine:
    return BatchedRuleSetBundleEngine(
        steps=[CapBatchedRuleSetBundleAdjuster(cap=32767.0), MinimumBatchedRuleSetBundleAdjuster(minimum=47.5), PercentBatchedRuleSetBundleAdjuster(percent=11.6), RoundingBatchedRuleSetBundleAdjuster(step=1.0)],
        trace=[],
        floor=4.8,
        ceiling=8202.4,
    )


@dataclass
class BatchedRuleSetBundleView:
    """How screens and exports show a batched rule set bundle."""

    code_text: str
    name: str
    owner_id_text: str
    reviewer: str
    contact_email_text: str
    phone: str
    quantity: str
    status_label: str


def to_batched_rule_set_bundle_view(item: BatchedRuleSetBundle) -> BatchedRuleSetBundleView:
    return BatchedRuleSetBundleView(
        code_text=truncate(item.code, 80),
        name=item.name,
        owner_id_text=item.owner_id,
        reviewer=item.reviewer,
        contact_email_text=item.contact_email,
        phone=truncate(item.phone, 40),
        quantity=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_batched_rule_set_bundle_views(items: list[BatchedRuleSetBundle]) -> list[BatchedRuleSetBundleView]:
    views: list[BatchedRuleSetBundleView] = []
    for item in items:
        views.append(to_batched_rule_set_bundle_view(item))
    return views


def sum_batched_rule_set_bundle_view(view: BatchedRuleSetBundleView) -> float:
    parsed_quantity = int(view.quantity)
    return float(parsed_quantity)


@dataclass
class BatchedRuleSetBundleReport:
    """Totals of batched rule set bundles by name."""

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


def build_batched_rule_set_bundle_report(
    title: str,
    items: list[BatchedRuleSetBundle],
    clock: Clock,
) -> BatchedRuleSetBundleReport:
    groups: dict[str, list[BatchedRuleSetBundle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedRuleSetBundle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return BatchedRuleSetBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_batched_rule_set_bundle_code(code: str) -> str:
    """Puts a batched rule set bundle code in its canonical BRSB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BRSB-"):
        return clean
    return f"BRSB-{clean.replace(' ', '-')}"


def classify_batched_rule_set_bundle(score: float) -> str:
    """Names the band a batched rule set bundle score falls in."""
    if score < 28.5:
        return "watch"
    if score < 66.1:
        return "elevated"
    return "high"


def batched_rule_set_bundle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.62
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_primary_quarantine_mappings_for_bundle(items: list[PrimaryQuarantineMapping]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_batched_rule_set_bundles_from_mapping(
    items: list[PrimaryQuarantineMapping],
) -> list[BatchedRuleSetBundle]:
    out: list[BatchedRuleSetBundle] = []
    for item in items:
        derived = new_batched_rule_set_bundle(item.code + "-next", item.label())
        out.append(derived)
    return out


def compute_batched_rule_set_bundle(item: BatchedRuleSetBundle) -> str:
    return classify_scheduled_quarantine_rule(item.measured_value())
