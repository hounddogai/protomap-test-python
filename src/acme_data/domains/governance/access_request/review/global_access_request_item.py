"""Global access request items: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlobalAccessRequestItemStatus(StrEnum):
    """Where a global access request item is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class GlobalAccessRequestItem:
    """One global access request item, with what the planners need to act on it."""

    code: str
    label: str
    revision: int
    version: int
    sample_rate: float
    dataset_id: str
    discount: float
    reviewer: str
    notes: str
    retries: int
    status: GlobalAccessRequestItemStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalAccessRequestItemStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: GlobalAccessRequestItemStatus) -> bool:
        match self.status:
            case GlobalAccessRequestItemStatus.PLANNED:
                return next_ == GlobalAccessRequestItemStatus.IN_PROGRESS or next_ == GlobalAccessRequestItemStatus.COMPLETED
            case GlobalAccessRequestItemStatus.SCHEDULED:
                return next_ == GlobalAccessRequestItemStatus.CANCELLED
            case GlobalAccessRequestItemStatus.IN_PROGRESS:
                return next_ == GlobalAccessRequestItemStatus.COMPLETED
            case GlobalAccessRequestItemStatus.COMPLETED:
                return next_ == GlobalAccessRequestItemStatus.CANCELLED
        return False

    def move_to(self, next_: GlobalAccessRequestItemStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global access request item {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def effective_exposure(self) -> float:
        return round(float(self.retries) - float(self.revision), 2)

    def copy(self) -> GlobalAccessRequestItem:
        return GlobalAccessRequestItem(
            code=self.code,
            label=self.label,
            revision=self.revision,
            version=self.version,
            sample_rate=self.sample_rate,
            dataset_id=self.dataset_id,
            discount=self.discount,
            reviewer=self.reviewer,
            notes=self.notes,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_global_access_request_item(code: str, label: str) -> GlobalAccessRequestItem:
    """Starts a global access request item in status planned."""
    return GlobalAccessRequestItem(
        code=code,
        label=label,
        revision=0,
        version=0,
        sample_rate=0.0,
        dataset_id="",
        discount=0.0,
        reviewer="",
        notes="",
        retries=0,
        status=GlobalAccessRequestItemStatus.PLANNED,
    )


class GlobalAccessRequestItemRule(Protocol):
    """A rule a global access request item must pass. Check returns its problems, or none."""

    def check(self, item: GlobalAccessRequestItem) -> list[str]: ...


@dataclass
class GlobalAccessRequestItemSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: GlobalAccessRequestItem) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class GlobalAccessRequestItemLabelLengthRule:
    max_length: int

    def check(self, item: GlobalAccessRequestItem) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalAccessRequestItemReviewerLengthRule:
    max_length: int

    def check(self, item: GlobalAccessRequestItem) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalAccessRequestItemRequiredCodeRule:
    message: str

    def check(self, item: GlobalAccessRequestItem) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalAccessRequestItemRequiredReviewerRule:
    message: str

    def check(self, item: GlobalAccessRequestItem) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalAccessRequestItemValidator:
    """Runs every rule of a global access request item."""

    rules: list[GlobalAccessRequestItemRule]

    def validate(self, item: GlobalAccessRequestItem) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalAccessRequestItem) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalAccessRequestItem]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_access_request_item_validator() -> GlobalAccessRequestItemValidator:
    return GlobalAccessRequestItemValidator(
        rules=[GlobalAccessRequestItemSampleRateRangeRule(min=4.4, max=4007.5), GlobalAccessRequestItemLabelLengthRule(max_length=86400), GlobalAccessRequestItemReviewerLengthRule(max_length=3600), GlobalAccessRequestItemRequiredCodeRule(message="global access request item needs a value"), GlobalAccessRequestItemRequiredReviewerRule(message="global access request item needs an entry")],
    )


class GlobalAccessRequestItemStore(Protocol):
    """Keeps global access request items by code."""

    def find(self, code: str) -> GlobalAccessRequestItem | None: ...

    def save(self, item: GlobalAccessRequestItem) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalAccessRequestItem]: ...


@dataclass
class MemoryGlobalAccessRequestItemStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalAccessRequestItem]
    order: list[str]

    def find(self, code: str) -> GlobalAccessRequestItem | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalAccessRequestItem) -> None:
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

    def list(self) -> list[GlobalAccessRequestItem]:
        out: list[GlobalAccessRequestItem] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_access_request_item_store() -> GlobalAccessRequestItemStore:
    return MemoryGlobalAccessRequestItemStore(items={}, order=[])


@dataclass
class CachedGlobalAccessRequestItemStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalAccessRequestItemStore
    entries: dict[str, GlobalAccessRequestItem]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalAccessRequestItem | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalAccessRequestItem | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalAccessRequestItem) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalAccessRequestItem]:
        return self.inner.list()


def new_cached_global_access_request_item_store(
    inner: MemoryGlobalAccessRequestItemStore,
    ttl: int,
    clock: Clock,
) -> GlobalAccessRequestItemStore:
    return CachedGlobalAccessRequestItemStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalAccessRequestItemQuery:
    """Selects global access request items. Empty fields match all."""

    label: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalAccessRequestItem) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalAccessRequestItem]) -> list[GlobalAccessRequestItem]:
        matched: list[GlobalAccessRequestItem] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_access_request_items(
    store: GlobalAccessRequestItemStore,
    query: GlobalAccessRequestItemQuery,
) -> list[GlobalAccessRequestItem]:
    return query.apply(store.list())


class GlobalAccessRequestItemAdjuster(Protocol):
    """One step of the global access request item calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalAccessRequestItem, value: float) -> float: ...


@dataclass
class FlaggedGlobalAccessRequestItemAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalAccessRequestItem, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelGlobalAccessRequestItemAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: GlobalAccessRequestItem, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumGlobalAccessRequestItemAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalAccessRequestItem, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentGlobalAccessRequestItemAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalAccessRequestItem, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredGlobalAccessRequestItemAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalAccessRequestItem, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapGlobalAccessRequestItemAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalAccessRequestItem, value: float) -> float:
        return min(value, self.cap)


@dataclass
class GlobalAccessRequestItemEngine:
    """Runs the global access request item steps in order and keeps a trace of each."""

    steps: list[GlobalAccessRequestItemAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GlobalAccessRequestItem) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[GlobalAccessRequestItem]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_global_access_request_item_engine(flags: Registry) -> GlobalAccessRequestItemEngine:
    return GlobalAccessRequestItemEngine(
        steps=[FlaggedGlobalAccessRequestItemAdjuster(flags=flags, flag="global-access-request-item-strict", percent=9.0), LabelGlobalAccessRequestItemAdjuster(factors={"retail": 1.34, "south": 1.03}), MinimumGlobalAccessRequestItemAdjuster(minimum=24.0), PercentGlobalAccessRequestItemAdjuster(percent=-3.4), TieredGlobalAccessRequestItemAdjuster(bounds=[1419.0, 2124.0, 4421.0], rates=[1.12, 0.98, 0.99]), CapGlobalAccessRequestItemAdjuster(cap=17805.0)],
        trace=[],
        floor=0.5,
        ceiling=88037.0,
    )


@dataclass
class GlobalAccessRequestItemView:
    """How screens and exports show a global access request item."""

    code: str
    label: str
    revision: str
    version: str
    sample_rate: str
    dataset_id: str
    discount_text: str
    reviewer: str
    notes: str
    retries: str
    status_label: str


def to_global_access_request_item_view(item: GlobalAccessRequestItem) -> GlobalAccessRequestItemView:
    return GlobalAccessRequestItemView(
        code=truncate(item.code, 40),
        label=item.label,
        revision=str(item.revision),
        version=str(item.version),
        sample_rate=format(item.sample_rate, ".2f"),
        dataset_id=item.dataset_id,
        discount_text=format(item.discount, ".2f"),
        reviewer=item.reviewer,
        notes=truncate(item.notes, 80),
        retries=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_global_access_request_item_views(items: list[GlobalAccessRequestItem]) -> list[GlobalAccessRequestItemView]:
    views: list[GlobalAccessRequestItemView] = []
    for item in items:
        views.append(to_global_access_request_item_view(item))
    return views


def sum_global_access_request_item_view(view: GlobalAccessRequestItemView) -> float:
    parsed_revision = int(view.revision)
    parsed_version = int(view.version)
    parsed_sample_rate = float(view.sample_rate)
    return float(parsed_revision) + float(parsed_version) + parsed_sample_rate


@dataclass
class GlobalAccessRequestItemReport:
    """Totals of global access request items by label."""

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


def build_global_access_request_item_report(
    title: str,
    items: list[GlobalAccessRequestItem],
    clock: Clock,
) -> GlobalAccessRequestItemReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return GlobalAccessRequestItemReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def global_access_request_item_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def normalize_global_access_request_item_code(code: str) -> str:
    """Puts a global access request item code in its canonical GARI- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GARI-"):
        return clean
    return f"GARI-{clean.replace(' ', '-')}"


def probe_global_access_request_item() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-access-request-item")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
