"""Default cell run estimates: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultCellRunEstimateStatus(StrEnum):
    """Where a default cell run estimate is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class DefaultCellRunEstimate:
    """A default cell run estimate as the cell run team keeps it."""

    code: str
    title: str
    drift: float
    sequence: int
    currency: str
    bytes_scanned: int
    region: str
    accuracy: float
    rate: float
    category: str
    amount: float
    status: DefaultCellRunEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultCellRunEstimateStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: DefaultCellRunEstimateStatus) -> bool:
        match self.status:
            case DefaultCellRunEstimateStatus.DRAFT:
                return next_ == DefaultCellRunEstimateStatus.SUSPENDED or next_ == DefaultCellRunEstimateStatus.CLOSED
            case DefaultCellRunEstimateStatus.PENDING:
                match next_:
                    case DefaultCellRunEstimateStatus.CLOSED:
                        return True
                return False
            case DefaultCellRunEstimateStatus.ACTIVE:
                match next_:
                    case DefaultCellRunEstimateStatus.CLOSED:
                        return True
                return False
            case DefaultCellRunEstimateStatus.SUSPENDED:
                return next_ == DefaultCellRunEstimateStatus.CLOSED
        return False

    def move_to(self, next_: DefaultCellRunEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default cell run estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'default cell run estimate'} {self.code}"

    def weighted_total(self) -> float:
        return round(self.drift + self.rate, 2)

    def copy(self) -> DefaultCellRunEstimate:
        return DefaultCellRunEstimate(
            code=self.code,
            title=self.title,
            drift=self.drift,
            sequence=self.sequence,
            currency=self.currency,
            bytes_scanned=self.bytes_scanned,
            region=self.region,
            accuracy=self.accuracy,
            rate=self.rate,
            category=self.category,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_default_cell_run_estimate(code: str, title: str) -> DefaultCellRunEstimate:
    """Starts a default cell run estimate in status draft."""
    return DefaultCellRunEstimate(
        code=code,
        title=title,
        drift=0.0,
        sequence=0,
        currency="",
        bytes_scanned=0,
        region="",
        accuracy=0.0,
        rate=0.0,
        category="",
        amount=0.0,
        status=DefaultCellRunEstimateStatus.DRAFT,
    )


class DefaultCellRunEstimateRule(Protocol):
    """A rule a default cell run estimate must pass. Check returns its problems, or none."""

    def check(self, item: DefaultCellRunEstimate) -> list[str]: ...


@dataclass
class DefaultCellRunEstimateRequiredRegionRule:
    message: str

    def check(self, item: DefaultCellRunEstimate) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultCellRunEstimateDriftRangeRule:
    min: float
    max: float

    def check(self, item: DefaultCellRunEstimate) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class DefaultCellRunEstimateSequenceRangeRule:
    min: int
    max: int

    def check(self, item: DefaultCellRunEstimate) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultCellRunEstimateRegionLengthRule:
    max_length: int

    def check(self, item: DefaultCellRunEstimate) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultCellRunEstimateTitleLengthRule:
    max_length: int

    def check(self, item: DefaultCellRunEstimate) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultCellRunEstimateValidator:
    """Runs every rule of a default cell run estimate."""

    rules: list[DefaultCellRunEstimateRule]

    def validate(self, item: DefaultCellRunEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultCellRunEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultCellRunEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_cell_run_estimate_validator() -> DefaultCellRunEstimateValidator:
    return DefaultCellRunEstimateValidator(
        rules=[DefaultCellRunEstimateRequiredRegionRule(message="default cell run estimate needs a value"), DefaultCellRunEstimateDriftRangeRule(min=0.9, max=3463.7), DefaultCellRunEstimateSequenceRangeRule(min=80, max=120), DefaultCellRunEstimateRegionLengthRule(max_length=86400), DefaultCellRunEstimateTitleLengthRule(max_length=64)],
    )


class DefaultCellRunEstimateStore(Protocol):
    """Keeps default cell run estimates by code."""

    def find(self, code: str) -> DefaultCellRunEstimate | None: ...

    def save(self, item: DefaultCellRunEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultCellRunEstimate]: ...


@dataclass
class MemoryDefaultCellRunEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultCellRunEstimate]
    order: list[str]

    def find(self, code: str) -> DefaultCellRunEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultCellRunEstimate) -> None:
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

    def list(self) -> list[DefaultCellRunEstimate]:
        out: list[DefaultCellRunEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_cell_run_estimate_store() -> DefaultCellRunEstimateStore:
    return MemoryDefaultCellRunEstimateStore(items={}, order=[])


@dataclass
class CachedDefaultCellRunEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultCellRunEstimateStore
    entries: dict[str, DefaultCellRunEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultCellRunEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultCellRunEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultCellRunEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultCellRunEstimate]:
        return self.inner.list()


def new_cached_default_cell_run_estimate_store(
    inner: MemoryDefaultCellRunEstimateStore,
    ttl: int,
    clock: Clock,
) -> DefaultCellRunEstimateStore:
    return CachedDefaultCellRunEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultCellRunEstimateQuery:
    """Selects default cell run estimates. Empty fields match all."""

    region: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultCellRunEstimate) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultCellRunEstimate]) -> list[DefaultCellRunEstimate]:
        matched: list[DefaultCellRunEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_cell_run_estimates(
    store: DefaultCellRunEstimateStore,
    query: DefaultCellRunEstimateQuery,
) -> list[DefaultCellRunEstimate]:
    return query.apply(store.list())


@dataclass
class DefaultCellRunEstimateView:
    """How screens and exports show a default cell run estimate."""

    code: str
    title_text: str
    drift_text: str
    sequence_text: str
    currency_text: str
    bytes_scanned: str
    region: str
    accuracy: str
    rate_text: str
    category_text: str
    amount: str
    status_label: str


def to_default_cell_run_estimate_view(item: DefaultCellRunEstimate) -> DefaultCellRunEstimateView:
    return DefaultCellRunEstimateView(
        code=item.code,
        title_text=truncate(item.title, 120),
        drift_text=format(item.drift, ".2f"),
        sequence_text=str(item.sequence),
        currency_text=item.currency,
        bytes_scanned=str(item.bytes_scanned),
        region=truncate(item.region, 80),
        accuracy=format(item.accuracy, ".2f"),
        rate_text=format(item.rate, ".2f"),
        category_text=truncate(item.category, 120),
        amount=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_default_cell_run_estimate_views(items: list[DefaultCellRunEstimate]) -> list[DefaultCellRunEstimateView]:
    views: list[DefaultCellRunEstimateView] = []
    for item in items:
        views.append(to_default_cell_run_estimate_view(item))
    return views


def sum_default_cell_run_estimate_view(view: DefaultCellRunEstimateView) -> float:
    parsed_drift = float(view.drift_text)
    parsed_sequence = int(view.sequence_text)
    parsed_bytes_scanned = int(view.bytes_scanned)
    return parsed_drift + float(parsed_sequence) + float(parsed_bytes_scanned)


@dataclass
class DefaultCellRunEstimateReport:
    """Totals of default cell run estimates by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_default_cell_run_estimate_report(
    title: str,
    items: list[DefaultCellRunEstimate],
    clock: Clock,
) -> DefaultCellRunEstimateReport:
    groups: dict[str, list[DefaultCellRunEstimate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DefaultCellRunEstimate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_total()), 2)
        counts[key] = len(members)
    return DefaultCellRunEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DefaultCellRunEstimateWorkflow:
    """Moves default cell run estimates through their life cycle and keeps a journal of what it did."""

    store: DefaultCellRunEstimateStore
    validator: DefaultCellRunEstimateValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default cell run estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultCellRunEstimateStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default cell run estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultCellRunEstimateStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_default_cell_run_estimate_workflow(
    store: DefaultCellRunEstimateStore,
    clock: Clock,
) -> DefaultCellRunEstimateWorkflow:
    return DefaultCellRunEstimateWorkflow(
        store=store,
        validator=default_default_cell_run_estimate_validator(),
        clock=clock,
        journal=[],
    )


def merge_default_cell_run_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_default_cell_run_estimate_code(code: str) -> str:
    """Puts a default cell run estimate code in its canonical DCRE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DCRE-"):
        return clean
    return f"DCRE-{clean.replace(' ', '-')}"
