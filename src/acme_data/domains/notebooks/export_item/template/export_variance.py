"""Export variances: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ExportVarianceStatus(StrEnum):
    """Where a export variance is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ExportVariance:
    """One export variance, with what the planners need to act on it."""

    code: str
    title: str
    row_count: int
    drift: float
    null_ratio: float
    status: ExportVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExportVarianceStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ExportVarianceStatus) -> bool:
        match self.status:
            case ExportVarianceStatus.PROPOSED:
                return next_ == ExportVarianceStatus.APPROVED or next_ == ExportVarianceStatus.WITHDRAWN
            case ExportVarianceStatus.APPROVED:
                match next_:
                    case ExportVarianceStatus.REJECTED | ExportVarianceStatus.WITHDRAWN:
                        return True
                return False
            case ExportVarianceStatus.REJECTED:
                match next_:
                    case ExportVarianceStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ExportVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"export variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_exposure(self) -> float:
        return round(self.drift - self.null_ratio, 2)

    def copy(self) -> ExportVariance:
        return ExportVariance(
            code=self.code,
            title=self.title,
            row_count=self.row_count,
            drift=self.drift,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_export_variance(code: str, title: str) -> ExportVariance:
    """Starts a export variance in status proposed."""
    return ExportVariance(
        code=code,
        title=title,
        row_count=0,
        drift=0.0,
        null_ratio=0.0,
        status=ExportVarianceStatus.PROPOSED,
    )


class ExportVarianceRule(Protocol):
    """A rule a export variance must pass. Check returns its problems, or none."""

    def check(self, item: ExportVariance) -> list[str]: ...


@dataclass
class ExportVarianceRequiredTitleRule:
    message: str

    def check(self, item: ExportVariance) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ExportVarianceDriftRangeRule:
    min: float
    max: float

    def check(self, item: ExportVariance) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class ExportVarianceTitleLengthRule:
    max_length: int

    def check(self, item: ExportVariance) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExportVarianceValidator:
    """Runs every rule of a export variance."""

    rules: list[ExportVarianceRule]

    def validate(self, item: ExportVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExportVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExportVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_export_variance_validator() -> ExportVarianceValidator:
    return ExportVarianceValidator(
        rules=[ExportVarianceRequiredTitleRule(message="export variance needs a value"), ExportVarianceDriftRangeRule(min=6.1, max=1636.2), ExportVarianceTitleLengthRule(max_length=1000)],
    )


class ExportVarianceStore(Protocol):
    """Keeps export variances by code."""

    def find(self, code: str) -> ExportVariance | None: ...

    def save(self, item: ExportVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExportVariance]: ...


@dataclass
class MemoryExportVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExportVariance]
    order: list[str]

    def find(self, code: str) -> ExportVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExportVariance) -> None:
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

    def list(self) -> list[ExportVariance]:
        out: list[ExportVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_export_variance_store() -> ExportVarianceStore:
    return MemoryExportVarianceStore(items={}, order=[])


@dataclass
class CachedExportVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExportVarianceStore
    entries: dict[str, ExportVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExportVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExportVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExportVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExportVariance]:
        return self.inner.list()


def new_cached_export_variance_store(
    inner: MemoryExportVarianceStore,
    ttl: int,
    clock: Clock,
) -> ExportVarianceStore:
    return CachedExportVarianceStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExportVarianceQuery:
    """Selects export variances. Empty fields match all."""

    title: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: ExportVariance) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExportVariance]) -> list[ExportVariance]:
        matched: list[ExportVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_export_variances(store: ExportVarianceStore, query: ExportVarianceQuery) -> list[ExportVariance]:
    return query.apply(store.list())


@dataclass
class ExportVarianceView:
    """How screens and exports show a export variance."""

    code: str
    title: str
    row_count_text: str
    drift_text: str
    null_ratio_text: str
    status_label: str


def to_export_variance_view(item: ExportVariance) -> ExportVarianceView:
    return ExportVarianceView(
        code=truncate(item.code, 64),
        title=truncate(item.title, 40),
        row_count_text=str(item.row_count),
        drift_text=format(item.drift, ".2f"),
        null_ratio_text=format(item.null_ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_export_variance_views(items: list[ExportVariance]) -> list[ExportVarianceView]:
    views: list[ExportVarianceView] = []
    for item in items:
        views.append(to_export_variance_view(item))
    return views


def sum_export_variance_view(view: ExportVarianceView) -> float:
    parsed_row_count = int(view.row_count_text)
    parsed_drift = float(view.drift_text)
    parsed_null_ratio = float(view.null_ratio_text)
    return float(parsed_row_count) + parsed_drift + parsed_null_ratio


@dataclass
class ExportVarianceManager:
    """Moves export variances through their life cycle and keeps a journal of what it did."""

    store: ExportVarianceStore
    validator: ExportVarianceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExportVarianceStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExportVarianceStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_export_variance_manager(store: ExportVarianceStore, clock: Clock) -> ExportVarianceManager:
    return ExportVarianceManager(
        store=store,
        validator=default_export_variance_validator(),
        clock=clock,
        journal=[],
    )


def merge_export_variance_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def export_variance_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def probe_export_variance() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("export-variance")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def export_variance_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 65606.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 65606.0:
            break
        spent += amount
        accepted += 1
    return accepted
