"""Manual warehouse credit exceptions: the record, its validation rules, stores, calculation, views, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.query_cost.group.manual_query_cost_group import manual_query_cost_group_bucket
from acme_data.domains.costops.query_cost.group.strict_query_cost_review import StrictQueryCostReview
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class ManualWarehouseCreditExceptionStatus(StrEnum):
    """Where a manual warehouse credit exception is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ManualWarehouseCreditException:
    """One manual warehouse credit exception, with what the planners need to act on it."""

    code: str
    label: str
    sample_rate: float
    dataset_id: str
    minimum: float
    sequence: int
    threshold: float
    status: ManualWarehouseCreditExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualWarehouseCreditExceptionStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ManualWarehouseCreditExceptionStatus) -> bool:
        match self.status:
            case ManualWarehouseCreditExceptionStatus.OPEN:
                match next_:
                    case ManualWarehouseCreditExceptionStatus.REOPENED:
                        return True
                return False
            case ManualWarehouseCreditExceptionStatus.IN_REVIEW:
                match next_:
                    case ManualWarehouseCreditExceptionStatus.REOPENED | ManualWarehouseCreditExceptionStatus.ARCHIVED:
                        return True
                return False
            case ManualWarehouseCreditExceptionStatus.RESOLVED:
                return next_ == ManualWarehouseCreditExceptionStatus.REOPENED or next_ == ManualWarehouseCreditExceptionStatus.ARCHIVED
            case ManualWarehouseCreditExceptionStatus.REOPENED:
                match next_:
                    case ManualWarehouseCreditExceptionStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualWarehouseCreditExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual warehouse credit exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'manual warehouse credit exception'} {self.code}"

    def projected_load(self) -> float:
        return round(self.sample_rate - self.threshold, 2)

    def copy(self) -> ManualWarehouseCreditException:
        return ManualWarehouseCreditException(
            code=self.code,
            label=self.label,
            sample_rate=self.sample_rate,
            dataset_id=self.dataset_id,
            minimum=self.minimum,
            sequence=self.sequence,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_manual_warehouse_credit_exception(code: str, label: str) -> ManualWarehouseCreditException:
    """Starts a manual warehouse credit exception in status open."""
    return ManualWarehouseCreditException(
        code=code,
        label=label,
        sample_rate=0.0,
        dataset_id="",
        minimum=0.0,
        sequence=0,
        threshold=0.0,
        status=ManualWarehouseCreditExceptionStatus.OPEN,
    )


class ManualWarehouseCreditExceptionRule(Protocol):
    """A rule a manual warehouse credit exception must pass. Check returns its problems, or none."""

    def check(self, item: ManualWarehouseCreditException) -> list[str]: ...


@dataclass
class ManualWarehouseCreditExceptionRequiredCodeRule:
    message: str

    def check(self, item: ManualWarehouseCreditException) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualWarehouseCreditExceptionRequiredDatasetIdRule:
    message: str

    def check(self, item: ManualWarehouseCreditException) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualWarehouseCreditExceptionCodePrefixRule:
    prefix: str

    def check(self, item: ManualWarehouseCreditException) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualWarehouseCreditExceptionMinimumRangeRule:
    min: float
    max: float

    def check(self, item: ManualWarehouseCreditException) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class ManualWarehouseCreditExceptionThresholdRangeRule:
    min: float
    max: float

    def check(self, item: ManualWarehouseCreditException) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class ManualWarehouseCreditExceptionValidator:
    """Runs every rule of a manual warehouse credit exception."""

    rules: list[ManualWarehouseCreditExceptionRule]

    def validate(self, item: ManualWarehouseCreditException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualWarehouseCreditException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualWarehouseCreditException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_warehouse_credit_exception_validator() -> ManualWarehouseCreditExceptionValidator:
    return ManualWarehouseCreditExceptionValidator(
        rules=[ManualWarehouseCreditExceptionRequiredCodeRule(message="manual warehouse credit exception needs this field"), ManualWarehouseCreditExceptionRequiredDatasetIdRule(message="manual warehouse credit exception needs an entry"), ManualWarehouseCreditExceptionCodePrefixRule(prefix="Q"), ManualWarehouseCreditExceptionMinimumRangeRule(min=9.9, max=4733.5), ManualWarehouseCreditExceptionThresholdRangeRule(min=6.1, max=687.7)],
    )


class ManualWarehouseCreditExceptionStore(Protocol):
    """Keeps manual warehouse credit exceptions by code."""

    def find(self, code: str) -> ManualWarehouseCreditException | None: ...

    def save(self, item: ManualWarehouseCreditException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualWarehouseCreditException]: ...


@dataclass
class MemoryManualWarehouseCreditExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualWarehouseCreditException]
    order: list[str]

    def find(self, code: str) -> ManualWarehouseCreditException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualWarehouseCreditException) -> None:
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

    def list(self) -> list[ManualWarehouseCreditException]:
        out: list[ManualWarehouseCreditException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_warehouse_credit_exception_store() -> ManualWarehouseCreditExceptionStore:
    return MemoryManualWarehouseCreditExceptionStore(items={}, order=[])


@dataclass
class CachedManualWarehouseCreditExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualWarehouseCreditExceptionStore
    entries: dict[str, ManualWarehouseCreditException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualWarehouseCreditException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualWarehouseCreditException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualWarehouseCreditException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualWarehouseCreditException]:
        return self.inner.list()


def new_cached_manual_warehouse_credit_exception_store(
    inner: MemoryManualWarehouseCreditExceptionStore,
    ttl: int,
    clock: Clock,
) -> ManualWarehouseCreditExceptionStore:
    return CachedManualWarehouseCreditExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualWarehouseCreditExceptionQuery:
    """Selects manual warehouse credit exceptions. Empty fields match all."""

    label: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualWarehouseCreditException) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualWarehouseCreditException]) -> list[ManualWarehouseCreditException]:
        matched: list[ManualWarehouseCreditException] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_warehouse_credit_exceptions(
    store: ManualWarehouseCreditExceptionStore,
    query: ManualWarehouseCreditExceptionQuery,
) -> list[ManualWarehouseCreditException]:
    return query.apply(store.list())


class ManualWarehouseCreditExceptionModifier(Protocol):
    """One step of the manual warehouse credit exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualWarehouseCreditException, value: float) -> float: ...


@dataclass
class CapManualWarehouseCreditExceptionAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualWarehouseCreditException, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ManualWarehouseCreditExceptionSequenceOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sequence times {self.weight}"

    def adjust(self, item: ManualWarehouseCreditException, value: float) -> float:
        return value + float(item.sequence) * self.weight


@dataclass
class LabelManualWarehouseCreditExceptionAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ManualWarehouseCreditException, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentManualWarehouseCreditExceptionAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualWarehouseCreditException, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumManualWarehouseCreditExceptionAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualWarehouseCreditException, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredManualWarehouseCreditExceptionAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualWarehouseCreditException, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ManualWarehouseCreditExceptionEngine:
    """Runs the manual warehouse credit exception steps in order and keeps a trace of each."""

    steps: list[ManualWarehouseCreditExceptionModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ManualWarehouseCreditException) -> float:
        current = item.projected_load()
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

    def evaluate_all(self, items: list[ManualWarehouseCreditException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_manual_warehouse_credit_exception_engine() -> ManualWarehouseCreditExceptionEngine:
    return ManualWarehouseCreditExceptionEngine(
        steps=[CapManualWarehouseCreditExceptionAdjuster(cap=38419.0), ManualWarehouseCreditExceptionSequenceOffsetAdjuster(weight=1.43), LabelManualWarehouseCreditExceptionAdjuster(factors={"central": 0.87, "east": 1.3, "north": 0.95}), PercentManualWarehouseCreditExceptionAdjuster(percent=2.1), MinimumManualWarehouseCreditExceptionAdjuster(minimum=2.3), TieredManualWarehouseCreditExceptionAdjuster(bounds=[480.0, 761.0, 5587.0], rates=[1.14, 0.92, 0.84])],
        trace=[],
        floor=1.4,
        ceiling=11206.3,
    )


@dataclass
class ManualWarehouseCreditExceptionView:
    """How screens and exports show a manual warehouse credit exception."""

    code: str
    label_text: str
    sample_rate_text: str
    dataset_id: str
    minimum: str
    sequence: str
    threshold: str
    status_label: str


def to_manual_warehouse_credit_exception_view(
    item: ManualWarehouseCreditException,
) -> ManualWarehouseCreditExceptionView:
    return ManualWarehouseCreditExceptionView(
        code=item.code,
        label_text=item.label,
        sample_rate_text=format(item.sample_rate, ".2f"),
        dataset_id=item.dataset_id,
        minimum=format(item.minimum, ".2f"),
        sequence=str(item.sequence),
        threshold=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_manual_warehouse_credit_exception_views(
    items: list[ManualWarehouseCreditException],
) -> list[ManualWarehouseCreditExceptionView]:
    views: list[ManualWarehouseCreditExceptionView] = []
    for item in items:
        views.append(to_manual_warehouse_credit_exception_view(item))
    return views


def sum_manual_warehouse_credit_exception_view(view: ManualWarehouseCreditExceptionView) -> float:
    parsed_sample_rate = float(view.sample_rate_text)
    parsed_minimum = float(view.minimum)
    parsed_sequence = int(view.sequence)
    return parsed_sample_rate + parsed_minimum + float(parsed_sequence)


def normalize_manual_warehouse_credit_exception_code(code: str) -> str:
    """Puts a manual warehouse credit exception code in its canonical MWCE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MWCE-"):
        return clean
    return f"MWCE-{clean.replace(' ', '-')}"


def merge_manual_warehouse_credit_exception_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def manual_warehouse_credit_exception_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.48
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def manual_warehouse_credit_exception_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def summarize_strict_query_cost_reviews_for_exception(items: list[StrictQueryCostReview]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_manual_warehouse_credit_exceptions_from_review(
    items: list[StrictQueryCostReview],
) -> list[ManualWarehouseCreditException]:
    out: list[ManualWarehouseCreditException] = []
    for item in items:
        derived = new_manual_warehouse_credit_exception(item.code + "-draft", item.label())
        out.append(derived)
    return out


def summarize_manual_warehouse_credit_exception(item: ManualWarehouseCreditException) -> str:
    return manual_query_cost_group_bucket(item.projected_load())
