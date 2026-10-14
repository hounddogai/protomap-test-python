"""Manual quarantine estimates: the record, its stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualQuarantineEstimateStatus(StrEnum):
    """Where a manual quarantine estimate is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ManualQuarantineEstimate:
    """A manual quarantine estimate as the quarantine team keeps it."""

    code: str
    name: str
    category: str
    title: str
    label: str
    amount: float
    version: int
    grace_days: int
    accuracy: float
    dataset_id: str
    feature_name: str
    status: ManualQuarantineEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualQuarantineEstimateStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ManualQuarantineEstimateStatus) -> bool:
        match self.status:
            case ManualQuarantineEstimateStatus.PROPOSED:
                return next_ == ManualQuarantineEstimateStatus.REJECTED
            case ManualQuarantineEstimateStatus.APPROVED:
                match next_:
                    case ManualQuarantineEstimateStatus.REJECTED | ManualQuarantineEstimateStatus.WITHDRAWN:
                        return True
                return False
            case ManualQuarantineEstimateStatus.REJECTED:
                match next_:
                    case ManualQuarantineEstimateStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ManualQuarantineEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual quarantine estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.name}]"

    def effective_exposure(self) -> float:
        return round(float(self.version) + self.amount, 2)

    def copy(self) -> ManualQuarantineEstimate:
        return ManualQuarantineEstimate(
            code=self.code,
            name=self.name,
            category=self.category,
            title=self.title,
            label=self.label,
            amount=self.amount,
            version=self.version,
            grace_days=self.grace_days,
            accuracy=self.accuracy,
            dataset_id=self.dataset_id,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_manual_quarantine_estimate(code: str, name: str) -> ManualQuarantineEstimate:
    """Starts a manual quarantine estimate in status proposed."""
    return ManualQuarantineEstimate(
        code=code,
        name=name,
        category="",
        title="",
        label="",
        amount=0.0,
        version=0,
        grace_days=0,
        accuracy=0.0,
        dataset_id="",
        feature_name="",
        status=ManualQuarantineEstimateStatus.PROPOSED,
    )


class ManualQuarantineEstimateStore(Protocol):
    """Keeps manual quarantine estimates by code."""

    def find(self, code: str) -> ManualQuarantineEstimate | None: ...

    def save(self, item: ManualQuarantineEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualQuarantineEstimate]: ...


@dataclass
class MemoryManualQuarantineEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualQuarantineEstimate]
    order: list[str]

    def find(self, code: str) -> ManualQuarantineEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualQuarantineEstimate) -> None:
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

    def list(self) -> list[ManualQuarantineEstimate]:
        out: list[ManualQuarantineEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_quarantine_estimate_store() -> ManualQuarantineEstimateStore:
    return MemoryManualQuarantineEstimateStore(items={}, order=[])


@dataclass
class CachedManualQuarantineEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualQuarantineEstimateStore
    entries: dict[str, ManualQuarantineEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualQuarantineEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualQuarantineEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualQuarantineEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualQuarantineEstimate]:
        return self.inner.list()


def new_cached_manual_quarantine_estimate_store(
    inner: MemoryManualQuarantineEstimateStore,
    ttl: int,
    clock: Clock,
) -> ManualQuarantineEstimateStore:
    return CachedManualQuarantineEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualQuarantineEstimateQuery:
    """Selects manual quarantine estimates. Empty fields match all."""

    category: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualQuarantineEstimate) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualQuarantineEstimate]) -> list[ManualQuarantineEstimate]:
        matched: list[ManualQuarantineEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_quarantine_estimates(
    store: ManualQuarantineEstimateStore,
    query: ManualQuarantineEstimateQuery,
) -> list[ManualQuarantineEstimate]:
    return query.apply(store.list())


@dataclass
class ManualQuarantineEstimateView:
    """How screens and exports show a manual quarantine estimate."""

    code: str
    name_text: str
    category: str
    title: str
    label: str
    amount: str
    version: str
    grace_days_text: str
    accuracy_text: str
    dataset_id: str
    feature_name: str
    status_label: str


def to_manual_quarantine_estimate_view(item: ManualQuarantineEstimate) -> ManualQuarantineEstimateView:
    return ManualQuarantineEstimateView(
        code=item.code,
        name_text=truncate(item.name, 40),
        category=truncate(item.category, 80),
        title=item.title,
        label=truncate(item.label, 80),
        amount=format(item.amount, ".2f"),
        version=str(item.version),
        grace_days_text=str(item.grace_days),
        accuracy_text=format(item.accuracy, ".2f"),
        dataset_id=truncate(item.dataset_id, 40),
        feature_name=truncate(item.feature_name, 64),
        status_label=f"{item.status}".upper(),
    )


def to_manual_quarantine_estimate_views(
    items: list[ManualQuarantineEstimate],
) -> list[ManualQuarantineEstimateView]:
    views: list[ManualQuarantineEstimateView] = []
    for item in items:
        views.append(to_manual_quarantine_estimate_view(item))
    return views


def sum_manual_quarantine_estimate_view(view: ManualQuarantineEstimateView) -> float:
    parsed_amount = float(view.amount)
    parsed_version = int(view.version)
    parsed_grace_days = int(view.grace_days_text)
    return parsed_amount + float(parsed_version) + float(parsed_grace_days)


@dataclass
class ManualQuarantineEstimateReport:
    """Totals of manual quarantine estimates by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_manual_quarantine_estimate_report(
    title: str,
    items: list[ManualQuarantineEstimate],
    clock: Clock,
) -> ManualQuarantineEstimateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return ManualQuarantineEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_manual_quarantine_estimate_code(code: str) -> str:
    """Puts a manual quarantine estimate code in its canonical MQE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MQE-"):
        return clean
    return f"MQE-{clean.replace(' ', '-')}"


def probe_manual_quarantine_estimate() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-quarantine-estimate")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
