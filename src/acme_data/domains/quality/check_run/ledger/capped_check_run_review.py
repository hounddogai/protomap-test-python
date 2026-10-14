"""Capped check run reviews: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedCheckRunReviewStatus(StrEnum):
    """Where a capped check run review is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class CappedCheckRunReview:
    """A capped check run review as the check run team keeps it."""

    code: str
    title: str
    watermark: int
    bytes_scanned: int
    updated_at: int
    drift: float
    window_days: int
    status: CappedCheckRunReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedCheckRunReviewStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: CappedCheckRunReviewStatus) -> bool:
        match self.status:
            case CappedCheckRunReviewStatus.NEW:
                match next_:
                    case CappedCheckRunReviewStatus.QUEUED:
                        return True
                return False
            case CappedCheckRunReviewStatus.QUEUED:
                return next_ == CappedCheckRunReviewStatus.RUNNING
            case CappedCheckRunReviewStatus.RUNNING:
                return next_ == CappedCheckRunReviewStatus.DONE or next_ == CappedCheckRunReviewStatus.FAILED
            case CappedCheckRunReviewStatus.DONE:
                match next_:
                    case CappedCheckRunReviewStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedCheckRunReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped check run review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'capped check run review'} {self.code}"

    def weighted_total(self) -> float:
        return round(self.drift * float(self.window_days), 2)

    def copy(self) -> CappedCheckRunReview:
        return CappedCheckRunReview(
            code=self.code,
            title=self.title,
            watermark=self.watermark,
            bytes_scanned=self.bytes_scanned,
            updated_at=self.updated_at,
            drift=self.drift,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_capped_check_run_review(code: str, title: str) -> CappedCheckRunReview:
    """Starts a capped check run review in status new."""
    return CappedCheckRunReview(
        code=code,
        title=title,
        watermark=0,
        bytes_scanned=0,
        updated_at=0,
        drift=0.0,
        window_days=0,
        status=CappedCheckRunReviewStatus.NEW,
    )


class CappedCheckRunReviewRule(Protocol):
    """A rule a capped check run review must pass. Check returns its problems, or none."""

    def check(self, item: CappedCheckRunReview) -> list[str]: ...


@dataclass
class CappedCheckRunReviewDriftRangeRule:
    min: float
    max: float

    def check(self, item: CappedCheckRunReview) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedCheckRunReviewBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: CappedCheckRunReview) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedCheckRunReviewRequiredCodeRule:
    message: str

    def check(self, item: CappedCheckRunReview) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedCheckRunReviewCodeLengthRule:
    max_length: int

    def check(self, item: CappedCheckRunReview) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedCheckRunReviewWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: CappedCheckRunReview) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class CappedCheckRunReviewValidator:
    """Runs every rule of a capped check run review."""

    rules: list[CappedCheckRunReviewRule]

    def validate(self, item: CappedCheckRunReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedCheckRunReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedCheckRunReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_check_run_review_validator() -> CappedCheckRunReviewValidator:
    return CappedCheckRunReviewValidator(
        rules=[CappedCheckRunReviewDriftRangeRule(min=5.1, max=1143.9), CappedCheckRunReviewBytesScannedRangeRule(min=120, max=1000), CappedCheckRunReviewRequiredCodeRule(message="capped check run review needs an entry"), CappedCheckRunReviewCodeLengthRule(max_length=64), CappedCheckRunReviewWatermarkRangeRule(min=64, max=120)],
    )


class CappedCheckRunReviewStore(Protocol):
    """Keeps capped check run reviews by code."""

    def find(self, code: str) -> CappedCheckRunReview | None: ...

    def save(self, item: CappedCheckRunReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedCheckRunReview]: ...


@dataclass
class MemoryCappedCheckRunReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedCheckRunReview]
    order: list[str]

    def find(self, code: str) -> CappedCheckRunReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedCheckRunReview) -> None:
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

    def list(self) -> list[CappedCheckRunReview]:
        out: list[CappedCheckRunReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_check_run_review_store() -> CappedCheckRunReviewStore:
    return MemoryCappedCheckRunReviewStore(items={}, order=[])


@dataclass
class CachedCappedCheckRunReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedCheckRunReviewStore
    entries: dict[str, CappedCheckRunReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedCheckRunReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedCheckRunReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedCheckRunReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedCheckRunReview]:
        return self.inner.list()


def new_cached_capped_check_run_review_store(
    inner: MemoryCappedCheckRunReviewStore,
    ttl: int,
    clock: Clock,
) -> CappedCheckRunReviewStore:
    return CachedCappedCheckRunReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedCheckRunReviewQuery:
    """Selects capped check run reviews. Empty fields match all."""

    title: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedCheckRunReview) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedCheckRunReview]) -> list[CappedCheckRunReview]:
        matched: list[CappedCheckRunReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_check_run_reviews(
    store: CappedCheckRunReviewStore,
    query: CappedCheckRunReviewQuery,
) -> list[CappedCheckRunReview]:
    return query.apply(store.list())


class CappedCheckRunReviewModifier(Protocol):
    """One step of the capped check run review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedCheckRunReview, value: float) -> float: ...


@dataclass
class TitleCappedCheckRunReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: CappedCheckRunReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredCappedCheckRunReviewAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedCheckRunReview, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapCappedCheckRunReviewAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedCheckRunReview, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentCappedCheckRunReviewAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedCheckRunReview, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedCappedCheckRunReviewAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedCheckRunReview, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CappedCheckRunReviewBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: CappedCheckRunReview, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class CappedCheckRunReviewEngine:
    """Runs the capped check run review steps in order and keeps a trace of each."""

    steps: list[CappedCheckRunReviewModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CappedCheckRunReview) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[CappedCheckRunReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_capped_check_run_review_engine(flags: Registry) -> CappedCheckRunReviewEngine:
    return CappedCheckRunReviewEngine(
        steps=[TitleCappedCheckRunReviewAdjuster(factors={"retail": 1.07}), TieredCappedCheckRunReviewAdjuster(bounds=[6315.0, 6728.0, 6890.0], rates=[1.05, 0.89, 1.2]), CapCappedCheckRunReviewAdjuster(cap=40347.0), PercentCappedCheckRunReviewAdjuster(percent=18.8), FlaggedCappedCheckRunReviewAdjuster(flags=flags, flag="capped-check-run-review-default", percent=-9.7), CappedCheckRunReviewBytesScannedOffsetAdjuster(weight=1.87)],
        trace=[],
        floor=2.3,
        ceiling=10516.3,
    )


@dataclass
class CappedCheckRunReviewView:
    """How screens and exports show a capped check run review."""

    code: str
    title: str
    watermark_text: str
    bytes_scanned_text: str
    updated_at: str
    drift: str
    window_days_text: str
    status_label: str


def to_capped_check_run_review_view(item: CappedCheckRunReview) -> CappedCheckRunReviewView:
    return CappedCheckRunReviewView(
        code=item.code,
        title=item.title,
        watermark_text=str(item.watermark),
        bytes_scanned_text=str(item.bytes_scanned),
        updated_at=str(item.updated_at),
        drift=format(item.drift, ".2f"),
        window_days_text=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_capped_check_run_review_views(items: list[CappedCheckRunReview]) -> list[CappedCheckRunReviewView]:
    views: list[CappedCheckRunReviewView] = []
    for item in items:
        views.append(to_capped_check_run_review_view(item))
    return views


def sum_capped_check_run_review_view(view: CappedCheckRunReviewView) -> float:
    parsed_watermark = int(view.watermark_text)
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    parsed_updated_at = int(view.updated_at)
    return float(parsed_watermark) + float(parsed_bytes_scanned) + float(parsed_updated_at)


@dataclass
class CappedCheckRunReviewReport:
    """Totals of capped check run reviews by title."""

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


def build_capped_check_run_review_report(
    title: str,
    items: list[CappedCheckRunReview],
    clock: Clock,
) -> CappedCheckRunReviewReport:
    groups: dict[str, list[CappedCheckRunReview]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CappedCheckRunReview] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_total()), 2)
        counts[key] = len(members)
    return CappedCheckRunReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CappedCheckRunReviewManager:
    """Moves capped check run reviews through their life cycle and keeps a journal of what it did."""

    store: CappedCheckRunReviewStore
    validator: CappedCheckRunReviewValidator
    clock: Clock
    journal: list[str]
    engine: CappedCheckRunReviewEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped check run review {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedCheckRunReviewStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped check run review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedCheckRunReviewStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped check run review {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_capped_check_run_review_manager(
    store: CappedCheckRunReviewStore,
    clock: Clock,
    flags: Registry,
) -> CappedCheckRunReviewManager:
    return CappedCheckRunReviewManager(
        store=store,
        validator=default_capped_check_run_review_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_check_run_review_engine(flags),
    )


def capped_check_run_review_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_capped_check_run_review(score: float) -> str:
    """Names the band a capped check run review score falls in."""
    if score < 19.7:
        return "minimal"
    if score < 26.7:
        return "high"
    if score < 98.8:
        return "ok"
    return "medium"


def capped_check_run_review_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 16641.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 16641.0:
            break
        spent += amount
        accepted += 1
    return accepted
