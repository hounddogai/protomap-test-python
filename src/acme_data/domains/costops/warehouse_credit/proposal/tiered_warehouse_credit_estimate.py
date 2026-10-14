"""Tiered warehouse credit estimates: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TieredWarehouseCreditEstimateStatus(StrEnum):
    """Where a tiered warehouse credit estimate is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class TieredWarehouseCreditEstimate:
    """A tiered warehouse credit estimate as the warehouse credit team keeps it."""

    code: str
    title: str
    phone: str
    amount: float
    version: int
    approved: bool
    checksum: str
    quantity: int
    rate: float
    bytes_scanned: int
    status: TieredWarehouseCreditEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredWarehouseCreditEstimateStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: TieredWarehouseCreditEstimateStatus) -> bool:
        match self.status:
            case TieredWarehouseCreditEstimateStatus.PLANNED:
                return next_ == TieredWarehouseCreditEstimateStatus.IN_PROGRESS or next_ == TieredWarehouseCreditEstimateStatus.COMPLETED
            case TieredWarehouseCreditEstimateStatus.SCHEDULED:
                match next_:
                    case TieredWarehouseCreditEstimateStatus.COMPLETED | TieredWarehouseCreditEstimateStatus.CANCELLED:
                        return True
                return False
            case TieredWarehouseCreditEstimateStatus.IN_PROGRESS:
                return next_ == TieredWarehouseCreditEstimateStatus.COMPLETED or next_ == TieredWarehouseCreditEstimateStatus.CANCELLED
            case TieredWarehouseCreditEstimateStatus.COMPLETED:
                return next_ == TieredWarehouseCreditEstimateStatus.CANCELLED
        return False

    def move_to(self, next_: TieredWarehouseCreditEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered warehouse credit estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'tiered warehouse credit estimate'} {self.code}"

    def projected_total(self) -> float:
        return round(self.rate + float(self.version), 2)

    def copy(self) -> TieredWarehouseCreditEstimate:
        return TieredWarehouseCreditEstimate(
            code=self.code,
            title=self.title,
            phone=self.phone,
            amount=self.amount,
            version=self.version,
            approved=self.approved,
            checksum=self.checksum,
            quantity=self.quantity,
            rate=self.rate,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_tiered_warehouse_credit_estimate(code: str, title: str) -> TieredWarehouseCreditEstimate:
    """Starts a tiered warehouse credit estimate in status planned."""
    return TieredWarehouseCreditEstimate(
        code=code,
        title=title,
        phone="",
        amount=0.0,
        version=0,
        approved=False,
        checksum="",
        quantity=0,
        rate=0.0,
        bytes_scanned=0,
        status=TieredWarehouseCreditEstimateStatus.PLANNED,
    )


class TieredWarehouseCreditEstimateStore(Protocol):
    """Keeps tiered warehouse credit estimates by code."""

    def find(self, code: str) -> TieredWarehouseCreditEstimate | None: ...

    def save(self, item: TieredWarehouseCreditEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredWarehouseCreditEstimate]: ...


@dataclass
class MemoryTieredWarehouseCreditEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredWarehouseCreditEstimate]
    order: list[str]

    def find(self, code: str) -> TieredWarehouseCreditEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredWarehouseCreditEstimate) -> None:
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

    def list(self) -> list[TieredWarehouseCreditEstimate]:
        out: list[TieredWarehouseCreditEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_warehouse_credit_estimate_store() -> TieredWarehouseCreditEstimateStore:
    return MemoryTieredWarehouseCreditEstimateStore(items={}, order=[])


@dataclass
class CachedTieredWarehouseCreditEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredWarehouseCreditEstimateStore
    entries: dict[str, TieredWarehouseCreditEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredWarehouseCreditEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredWarehouseCreditEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredWarehouseCreditEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredWarehouseCreditEstimate]:
        return self.inner.list()


def new_cached_tiered_warehouse_credit_estimate_store(
    inner: MemoryTieredWarehouseCreditEstimateStore,
    ttl: int,
    clock: Clock,
) -> TieredWarehouseCreditEstimateStore:
    return CachedTieredWarehouseCreditEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredWarehouseCreditEstimateQuery:
    """Selects tiered warehouse credit estimates. Empty fields match all."""

    title: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredWarehouseCreditEstimate) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredWarehouseCreditEstimate]) -> list[TieredWarehouseCreditEstimate]:
        matched: list[TieredWarehouseCreditEstimate] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_warehouse_credit_estimates(
    store: TieredWarehouseCreditEstimateStore,
    query: TieredWarehouseCreditEstimateQuery,
) -> list[TieredWarehouseCreditEstimate]:
    return query.apply(store.list())


class TieredWarehouseCreditEstimateFactor(Protocol):
    """One step of the tiered warehouse credit estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredWarehouseCreditEstimate, value: float) -> float: ...


@dataclass
class MinimumTieredWarehouseCreditEstimateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredWarehouseCreditEstimate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapTieredWarehouseCreditEstimateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredWarehouseCreditEstimate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredWarehouseCreditEstimateBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: TieredWarehouseCreditEstimate, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class TieredWarehouseCreditEstimateEngine:
    """Runs the tiered warehouse credit estimate steps in order and keeps a trace of each."""

    steps: list[TieredWarehouseCreditEstimateFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: TieredWarehouseCreditEstimate) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[TieredWarehouseCreditEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_tiered_warehouse_credit_estimate_engine() -> TieredWarehouseCreditEstimateEngine:
    return TieredWarehouseCreditEstimateEngine(
        steps=[MinimumTieredWarehouseCreditEstimateAdjuster(minimum=42.4), CapTieredWarehouseCreditEstimateAdjuster(cap=18087.0), TieredWarehouseCreditEstimateBytesScannedOffsetAdjuster(weight=0.6)],
        trace=[],
        floor=0.8,
        ceiling=76725.8,
    )


@dataclass
class TieredWarehouseCreditEstimateView:
    """How screens and exports show a tiered warehouse credit estimate."""

    code: str
    title: str
    phone: str
    amount_text: str
    version: str
    approved: str
    checksum: str
    quantity: str
    rate: str
    bytes_scanned_text: str
    status_label: str


def to_tiered_warehouse_credit_estimate_view(
    item: TieredWarehouseCreditEstimate,
) -> TieredWarehouseCreditEstimateView:
    return TieredWarehouseCreditEstimateView(
        code=item.code,
        title=truncate(item.title, 120),
        phone=item.phone,
        amount_text=format(item.amount, ".2f"),
        version=str(item.version),
        approved=f"{item.approved}",
        checksum=item.checksum,
        quantity=str(item.quantity),
        rate=format(item.rate, ".2f"),
        bytes_scanned_text=str(item.bytes_scanned),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_warehouse_credit_estimate_views(
    items: list[TieredWarehouseCreditEstimate],
) -> list[TieredWarehouseCreditEstimateView]:
    views: list[TieredWarehouseCreditEstimateView] = []
    for item in items:
        views.append(to_tiered_warehouse_credit_estimate_view(item))
    return views


def sum_tiered_warehouse_credit_estimate_view(view: TieredWarehouseCreditEstimateView) -> float:
    parsed_amount = float(view.amount_text)
    parsed_version = int(view.version)
    parsed_quantity = int(view.quantity)
    return parsed_amount + float(parsed_version) + float(parsed_quantity)


@dataclass
class TieredWarehouseCreditEstimateReport:
    """Totals of tiered warehouse credit estimates by title."""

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


def build_tiered_warehouse_credit_estimate_report(
    title: str,
    items: list[TieredWarehouseCreditEstimate],
    clock: Clock,
) -> TieredWarehouseCreditEstimateReport:
    groups: dict[str, list[TieredWarehouseCreditEstimate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TieredWarehouseCreditEstimate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return TieredWarehouseCreditEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_tiered_warehouse_credit_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def tiered_warehouse_credit_estimate_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.25
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_tiered_warehouse_credit_estimate_code(code: str) -> str:
    """Puts a tiered warehouse credit estimate code in its canonical TWCE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TWCE-"):
        return clean
    return f"TWCE-{clean.replace(' ', '-')}"


def probe_tiered_warehouse_credit_estimate() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-warehouse-credit-estimate")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
