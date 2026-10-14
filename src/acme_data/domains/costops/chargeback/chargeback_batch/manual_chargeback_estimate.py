"""Manual chargeback estimates: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ManualChargebackEstimateStatus(StrEnum):
    """Where a manual chargeback estimate is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ManualChargebackEstimate:
    """The record of a manual chargeback estimate and its current status."""

    code: str
    title: str
    checksum: str
    tags: list[str]
    dataset_id: str
    locale: str
    quantity: int
    ratio: float
    ends_at: int
    created_at: int
    expires_at: int
    status: ManualChargebackEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualChargebackEstimateStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ManualChargebackEstimateStatus) -> bool:
        match self.status:
            case ManualChargebackEstimateStatus.NEW:
                return next_ == ManualChargebackEstimateStatus.FAILED
            case ManualChargebackEstimateStatus.QUEUED:
                return next_ == ManualChargebackEstimateStatus.RUNNING or next_ == ManualChargebackEstimateStatus.FAILED
            case ManualChargebackEstimateStatus.RUNNING:
                return next_ == ManualChargebackEstimateStatus.DONE
            case ManualChargebackEstimateStatus.DONE:
                return next_ == ManualChargebackEstimateStatus.FAILED
        return False

    def move_to(self, next_: ManualChargebackEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual chargeback estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_exposure(self) -> float:
        return round(float(self.expires_at) + float(self.created_at), 2)

    def copy(self) -> ManualChargebackEstimate:
        return ManualChargebackEstimate(
            code=self.code,
            title=self.title,
            checksum=self.checksum,
            tags=self.tags,
            dataset_id=self.dataset_id,
            locale=self.locale,
            quantity=self.quantity,
            ratio=self.ratio,
            ends_at=self.ends_at,
            created_at=self.created_at,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_manual_chargeback_estimate(code: str, title: str) -> ManualChargebackEstimate:
    """Starts a manual chargeback estimate in status new."""
    return ManualChargebackEstimate(
        code=code,
        title=title,
        checksum="",
        tags=[],
        dataset_id="",
        locale="",
        quantity=0,
        ratio=0.0,
        ends_at=0,
        created_at=0,
        expires_at=0,
        status=ManualChargebackEstimateStatus.NEW,
    )


class ManualChargebackEstimateRule(Protocol):
    """A rule a manual chargeback estimate must pass. Check returns its problems, or none."""

    def check(self, item: ManualChargebackEstimate) -> list[str]: ...


@dataclass
class ManualChargebackEstimateEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: ManualChargebackEstimate) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class ManualChargebackEstimateCodePrefixRule:
    prefix: str

    def check(self, item: ManualChargebackEstimate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualChargebackEstimateTitleLengthRule:
    max_length: int

    def check(self, item: ManualChargebackEstimate) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualChargebackEstimateRequiredDatasetIdRule:
    message: str

    def check(self, item: ManualChargebackEstimate) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualChargebackEstimateRequiredTitleRule:
    message: str

    def check(self, item: ManualChargebackEstimate) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualChargebackEstimateValidator:
    """Runs every rule of a manual chargeback estimate."""

    rules: list[ManualChargebackEstimateRule]

    def validate(self, item: ManualChargebackEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualChargebackEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualChargebackEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_chargeback_estimate_validator() -> ManualChargebackEstimateValidator:
    return ManualChargebackEstimateValidator(
        rules=[ManualChargebackEstimateEndsAtRangeRule(min=1000, max=86400), ManualChargebackEstimateCodePrefixRule(prefix="REF"), ManualChargebackEstimateTitleLengthRule(max_length=1000), ManualChargebackEstimateRequiredDatasetIdRule(message="manual chargeback estimate needs an entry"), ManualChargebackEstimateRequiredTitleRule(message="manual chargeback estimate needs an entry")],
    )


class ManualChargebackEstimateStore(Protocol):
    """Keeps manual chargeback estimates by code."""

    def find(self, code: str) -> ManualChargebackEstimate | None: ...

    def save(self, item: ManualChargebackEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualChargebackEstimate]: ...


@dataclass
class MemoryManualChargebackEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualChargebackEstimate]
    order: list[str]

    def find(self, code: str) -> ManualChargebackEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualChargebackEstimate) -> None:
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

    def list(self) -> list[ManualChargebackEstimate]:
        out: list[ManualChargebackEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_chargeback_estimate_store() -> ManualChargebackEstimateStore:
    return MemoryManualChargebackEstimateStore(items={}, order=[])


@dataclass
class CachedManualChargebackEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualChargebackEstimateStore
    entries: dict[str, ManualChargebackEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualChargebackEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualChargebackEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualChargebackEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualChargebackEstimate]:
        return self.inner.list()


def new_cached_manual_chargeback_estimate_store(
    inner: MemoryManualChargebackEstimateStore,
    ttl: int,
    clock: Clock,
) -> ManualChargebackEstimateStore:
    return CachedManualChargebackEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualChargebackEstimateQuery:
    """Selects manual chargeback estimates. Empty fields match all."""

    locale: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualChargebackEstimate) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualChargebackEstimate]) -> list[ManualChargebackEstimate]:
        matched: list[ManualChargebackEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_chargeback_estimates(
    store: ManualChargebackEstimateStore,
    query: ManualChargebackEstimateQuery,
) -> list[ManualChargebackEstimate]:
    return query.apply(store.list())


class ManualChargebackEstimateFactor(Protocol):
    """One step of the manual chargeback estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualChargebackEstimate, value: float) -> float: ...


@dataclass
class TieredManualChargebackEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualChargebackEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LocaleManualChargebackEstimateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: ManualChargebackEstimate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumManualChargebackEstimateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualChargebackEstimate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ManualChargebackEstimateEngine:
    """Runs the manual chargeback estimate steps in order and keeps a trace of each."""

    steps: list[ManualChargebackEstimateFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ManualChargebackEstimate) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualChargebackEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_manual_chargeback_estimate_engine() -> ManualChargebackEstimateEngine:
    return ManualChargebackEstimateEngine(
        steps=[TieredManualChargebackEstimateAdjuster(bounds=[3541.0, 8277.0, 9877.0], rates=[1.14, 0.87, 0.99]), LocaleManualChargebackEstimateAdjuster(factors={"east": 1.17, "north": 1.2}), MinimumManualChargebackEstimateAdjuster(minimum=37.1)],
        trace=[],
        floor=3.9,
        ceiling=54610.0,
    )


@dataclass
class ManualChargebackEstimateView:
    """How screens and exports show a manual chargeback estimate."""

    code_text: str
    title: str
    checksum: str
    dataset_id: str
    locale: str
    quantity: str
    ratio: str
    ends_at: str
    created_at: str
    expires_at: str
    status_label: str


def to_manual_chargeback_estimate_view(item: ManualChargebackEstimate) -> ManualChargebackEstimateView:
    return ManualChargebackEstimateView(
        code_text=item.code,
        title=item.title,
        checksum=truncate(item.checksum, 120),
        dataset_id=item.dataset_id,
        locale=item.locale,
        quantity=str(item.quantity),
        ratio=format(item.ratio, ".2f"),
        ends_at=str(item.ends_at),
        created_at=str(item.created_at),
        expires_at=str(item.expires_at),
        status_label=f"{item.status}".upper(),
    )


def to_manual_chargeback_estimate_views(
    items: list[ManualChargebackEstimate],
) -> list[ManualChargebackEstimateView]:
    views: list[ManualChargebackEstimateView] = []
    for item in items:
        views.append(to_manual_chargeback_estimate_view(item))
    return views


def sum_manual_chargeback_estimate_view(view: ManualChargebackEstimateView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_ratio = float(view.ratio)
    parsed_ends_at = int(view.ends_at)
    return float(parsed_quantity) + parsed_ratio + float(parsed_ends_at)


@dataclass
class ManualChargebackEstimateDesk:
    """Moves manual chargeback estimates through their life cycle and keeps a journal of what it did."""

    store: ManualChargebackEstimateStore
    validator: ManualChargebackEstimateValidator
    clock: Clock
    journal: list[str]
    engine: ManualChargebackEstimateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual chargeback estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualChargebackEstimateStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual chargeback estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualChargebackEstimateStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual chargeback estimate {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_manual_chargeback_estimate_desk(
    store: ManualChargebackEstimateStore,
    clock: Clock,
) -> ManualChargebackEstimateDesk:
    return ManualChargebackEstimateDesk(
        store=store,
        validator=default_manual_chargeback_estimate_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_chargeback_estimate_engine(),
    )


def manual_chargeback_estimate_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def classify_manual_chargeback_estimate(score: float) -> str:
    """Names the band a manual chargeback estimate score falls in."""
    if score < 30.5:
        return "medium"
    if score < 45.4:
        return "watch"
    return "critical"


def merge_manual_chargeback_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_manual_chargeback_estimate() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-chargeback-estimate")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
