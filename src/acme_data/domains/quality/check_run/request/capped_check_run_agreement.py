"""Capped check run agreements: the record, its stores, calculation, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.check_run.run_forecast.capped_check_run_budget import (
    CappedCheckRunBudget,
    classify_capped_check_run_budget,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CappedCheckRunAgreementStatus(StrEnum):
    """Where a capped check run agreement is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class CappedCheckRunAgreement:
    """A capped check run agreement as the check run team keeps it."""

    code: str
    label: str
    feature_name: str
    bytes_scanned: int
    model_id: str
    tags: list[str]
    checksum: str
    retries: int
    accuracy: float
    status: CappedCheckRunAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedCheckRunAgreementStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: CappedCheckRunAgreementStatus) -> bool:
        match self.status:
            case CappedCheckRunAgreementStatus.NEW:
                return next_ == CappedCheckRunAgreementStatus.RUNNING or next_ == CappedCheckRunAgreementStatus.FAILED
            case CappedCheckRunAgreementStatus.QUEUED:
                match next_:
                    case CappedCheckRunAgreementStatus.DONE | CappedCheckRunAgreementStatus.FAILED:
                        return True
                return False
            case CappedCheckRunAgreementStatus.RUNNING:
                return next_ == CappedCheckRunAgreementStatus.DONE or next_ == CappedCheckRunAgreementStatus.FAILED
            case CappedCheckRunAgreementStatus.DONE:
                return next_ == CappedCheckRunAgreementStatus.FAILED
        return False

    def move_to(self, next_: CappedCheckRunAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped check run agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'capped check run agreement'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_total(self) -> float:
        return round(float(self.bytes_scanned) * self.accuracy, 2)

    def copy(self) -> CappedCheckRunAgreement:
        return CappedCheckRunAgreement(
            code=self.code,
            label=self.label,
            feature_name=self.feature_name,
            bytes_scanned=self.bytes_scanned,
            model_id=self.model_id,
            tags=self.tags,
            checksum=self.checksum,
            retries=self.retries,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_capped_check_run_agreement(code: str, label: str) -> CappedCheckRunAgreement:
    """Starts a capped check run agreement in status new."""
    return CappedCheckRunAgreement(
        code=code,
        label=label,
        feature_name="",
        bytes_scanned=0,
        model_id="",
        tags=[],
        checksum="",
        retries=0,
        accuracy=0.0,
        status=CappedCheckRunAgreementStatus.NEW,
    )


class CappedCheckRunAgreementStore(Protocol):
    """Keeps capped check run agreements by code."""

    def find(self, code: str) -> CappedCheckRunAgreement | None: ...

    def save(self, item: CappedCheckRunAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedCheckRunAgreement]: ...


@dataclass
class MemoryCappedCheckRunAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedCheckRunAgreement]
    order: list[str]

    def find(self, code: str) -> CappedCheckRunAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedCheckRunAgreement) -> None:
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

    def list(self) -> list[CappedCheckRunAgreement]:
        out: list[CappedCheckRunAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_check_run_agreement_store() -> CappedCheckRunAgreementStore:
    return MemoryCappedCheckRunAgreementStore(items={}, order=[])


@dataclass
class CachedCappedCheckRunAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedCheckRunAgreementStore
    entries: dict[str, CappedCheckRunAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedCheckRunAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedCheckRunAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedCheckRunAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedCheckRunAgreement]:
        return self.inner.list()


def new_cached_capped_check_run_agreement_store(
    inner: MemoryCappedCheckRunAgreementStore,
    ttl: int,
    clock: Clock,
) -> CappedCheckRunAgreementStore:
    return CachedCappedCheckRunAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedCheckRunAgreementQuery:
    """Selects capped check run agreements. Empty fields match all."""

    label: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedCheckRunAgreement) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedCheckRunAgreement]) -> list[CappedCheckRunAgreement]:
        matched: list[CappedCheckRunAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_check_run_agreements(
    store: CappedCheckRunAgreementStore,
    query: CappedCheckRunAgreementQuery,
) -> list[CappedCheckRunAgreement]:
    return query.apply(store.list())


class CappedCheckRunAgreementFactor(Protocol):
    """One step of the capped check run agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedCheckRunAgreement, value: float) -> float: ...


@dataclass
class CapCappedCheckRunAgreementAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedCheckRunAgreement, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredCappedCheckRunAgreementAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedCheckRunAgreement, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumCappedCheckRunAgreementAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedCheckRunAgreement, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CappedCheckRunAgreementRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: CappedCheckRunAgreement, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class LabelCappedCheckRunAgreementAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: CappedCheckRunAgreement, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CappedCheckRunAgreementEngine:
    """Runs the capped check run agreement steps in order and keeps a trace of each."""

    steps: list[CappedCheckRunAgreementFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CappedCheckRunAgreement) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedCheckRunAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_capped_check_run_agreement_engine() -> CappedCheckRunAgreementEngine:
    return CappedCheckRunAgreementEngine(
        steps=[CapCappedCheckRunAgreementAdjuster(cap=3738.0), TieredCappedCheckRunAgreementAdjuster(bounds=[3519.0, 7283.0], rates=[1.1, 1.06]), MinimumCappedCheckRunAgreementAdjuster(minimum=41.9), CappedCheckRunAgreementRetriesOffsetAdjuster(weight=1.39), LabelCappedCheckRunAgreementAdjuster(factors={"south": 1.17, "east": 1.16, "west": 1.02})],
        trace=[],
        floor=1.9,
        ceiling=94820.5,
    )


@dataclass
class CappedCheckRunAgreementView:
    """How screens and exports show a capped check run agreement."""

    code: str
    label: str
    feature_name_text: str
    bytes_scanned: str
    model_id: str
    checksum: str
    retries_text: str
    accuracy: str
    status_label: str


def to_capped_check_run_agreement_view(item: CappedCheckRunAgreement) -> CappedCheckRunAgreementView:
    return CappedCheckRunAgreementView(
        code=item.code,
        label=item.label,
        feature_name_text=truncate(item.feature_name, 120),
        bytes_scanned=str(item.bytes_scanned),
        model_id=truncate(item.model_id, 64),
        checksum=item.checksum,
        retries_text=str(item.retries),
        accuracy=format(item.accuracy, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_capped_check_run_agreement_views(items: list[CappedCheckRunAgreement]) -> list[CappedCheckRunAgreementView]:
    views: list[CappedCheckRunAgreementView] = []
    for item in items:
        views.append(to_capped_check_run_agreement_view(item))
    return views


def sum_capped_check_run_agreement_view(view: CappedCheckRunAgreementView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_retries = int(view.retries_text)
    parsed_accuracy = float(view.accuracy)
    return float(parsed_bytes_scanned) + float(parsed_retries) + parsed_accuracy


@dataclass
class CappedCheckRunAgreementReport:
    """Totals of capped check run agreements by label."""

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


def build_capped_check_run_agreement_report(
    title: str,
    items: list[CappedCheckRunAgreement],
    clock: Clock,
) -> CappedCheckRunAgreementReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return CappedCheckRunAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def capped_check_run_agreement_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 18732.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 18732.0:
            break
        spent += amount
        accepted += 1
    return accepted


def capped_check_run_agreement_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def merge_capped_check_run_agreement_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_capped_check_run_budgets_for_agreement(items: list[CappedCheckRunBudget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_capped_check_run_agreements_from_budget(
    items: list[CappedCheckRunBudget],
) -> list[CappedCheckRunAgreement]:
    out: list[CappedCheckRunAgreement] = []
    for item in items:
        derived = new_capped_check_run_agreement(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def settle_capped_check_run_agreement(item: CappedCheckRunAgreement) -> str:
    return classify_capped_check_run_budget(item.weighted_total())
