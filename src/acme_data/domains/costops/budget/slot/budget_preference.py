"""Budget preferences: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BudgetPreferenceStatus(StrEnum):
    """Where a budget preference is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class BudgetPreference:
    """A budget preference. Its code is unique within a tenant."""

    code: str
    label: str
    visible: bool
    row_count: int
    revision: int
    external_ref: str
    batch_size: int
    grace_days: int
    status: BudgetPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BudgetPreferenceStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: BudgetPreferenceStatus) -> bool:
        match self.status:
            case BudgetPreferenceStatus.PLANNED:
                match next_:
                    case BudgetPreferenceStatus.SCHEDULED:
                        return True
                return False
            case BudgetPreferenceStatus.SCHEDULED:
                match next_:
                    case BudgetPreferenceStatus.COMPLETED | BudgetPreferenceStatus.CANCELLED:
                        return True
                return False
            case BudgetPreferenceStatus.IN_PROGRESS:
                match next_:
                    case BudgetPreferenceStatus.COMPLETED | BudgetPreferenceStatus.CANCELLED:
                        return True
                return False
            case BudgetPreferenceStatus.COMPLETED:
                return next_ == BudgetPreferenceStatus.CANCELLED
        return False

    def move_to(self, next_: BudgetPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"budget preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{'budget preference'} {self.code}"

    def net_load(self) -> float:
        return round(float(self.row_count) + float(self.batch_size), 2)

    def copy(self) -> BudgetPreference:
        return BudgetPreference(
            code=self.code,
            label=self.label,
            visible=self.visible,
            row_count=self.row_count,
            revision=self.revision,
            external_ref=self.external_ref,
            batch_size=self.batch_size,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_budget_preference(code: str, label: str) -> BudgetPreference:
    """Starts a budget preference in status planned."""
    return BudgetPreference(
        code=code,
        label=label,
        visible=False,
        row_count=0,
        revision=0,
        external_ref="",
        batch_size=0,
        grace_days=0,
        status=BudgetPreferenceStatus.PLANNED,
    )


class BudgetPreferenceRule(Protocol):
    """A rule a budget preference must pass. Check returns its problems, or none."""

    def check(self, item: BudgetPreference) -> list[str]: ...


@dataclass
class BudgetPreferenceBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: BudgetPreference) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class BudgetPreferenceGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: BudgetPreference) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class BudgetPreferenceAllowedLabelRule:
    allowed: list[str]

    def check(self, item: BudgetPreference) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is out of range"]
        return []


@dataclass
class BudgetPreferenceLabelLengthRule:
    max_length: int

    def check(self, item: BudgetPreference) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BudgetPreferenceRequiredLabelRule:
    message: str

    def check(self, item: BudgetPreference) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class BudgetPreferenceExternalRefLengthRule:
    max_length: int

    def check(self, item: BudgetPreference) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BudgetPreferenceValidator:
    """Runs every rule of a budget preference."""

    rules: list[BudgetPreferenceRule]

    def validate(self, item: BudgetPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BudgetPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BudgetPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_budget_preference_validator() -> BudgetPreferenceValidator:
    return BudgetPreferenceValidator(
        rules=[BudgetPreferenceBatchSizeRangeRule(min=32, max=120), BudgetPreferenceGraceDaysRangeRule(min=1000, max=3600), BudgetPreferenceAllowedLabelRule(allowed=[]), BudgetPreferenceLabelLengthRule(max_length=32), BudgetPreferenceRequiredLabelRule(message="budget preference needs an entry"), BudgetPreferenceExternalRefLengthRule(max_length=86400)],
    )


class BudgetPreferenceStore(Protocol):
    """Keeps budget preferences by code."""

    def find(self, code: str) -> BudgetPreference | None: ...

    def save(self, item: BudgetPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BudgetPreference]: ...


@dataclass
class MemoryBudgetPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BudgetPreference]
    order: list[str]

    def find(self, code: str) -> BudgetPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BudgetPreference) -> None:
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

    def list(self) -> list[BudgetPreference]:
        out: list[BudgetPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_budget_preference_store() -> BudgetPreferenceStore:
    return MemoryBudgetPreferenceStore(items={}, order=[])


@dataclass
class CachedBudgetPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBudgetPreferenceStore
    entries: dict[str, BudgetPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BudgetPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BudgetPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BudgetPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BudgetPreference]:
        return self.inner.list()


def new_cached_budget_preference_store(
    inner: MemoryBudgetPreferenceStore,
    ttl: int,
    clock: Clock,
) -> BudgetPreferenceStore:
    return CachedBudgetPreferenceStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BudgetPreferenceQuery:
    """Selects budget preferences. Empty fields match all."""

    label: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: BudgetPreference) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BudgetPreference]) -> list[BudgetPreference]:
        matched: list[BudgetPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_budget_preferences(store: BudgetPreferenceStore, query: BudgetPreferenceQuery) -> list[BudgetPreference]:
    return query.apply(store.list())


@dataclass
class BudgetPreferenceView:
    """How screens and exports show a budget preference."""

    code: str
    label: str
    visible: str
    row_count: str
    revision: str
    external_ref_text: str
    batch_size_text: str
    grace_days: str
    status_label: str


def to_budget_preference_view(item: BudgetPreference) -> BudgetPreferenceView:
    return BudgetPreferenceView(
        code=item.code,
        label=item.label,
        visible=f"{item.visible}",
        row_count=str(item.row_count),
        revision=str(item.revision),
        external_ref_text=truncate(item.external_ref, 40),
        batch_size_text=str(item.batch_size),
        grace_days=str(item.grace_days),
        status_label=f"{item.status}".upper(),
    )


def to_budget_preference_views(items: list[BudgetPreference]) -> list[BudgetPreferenceView]:
    views: list[BudgetPreferenceView] = []
    for item in items:
        views.append(to_budget_preference_view(item))
    return views


def sum_budget_preference_view(view: BudgetPreferenceView) -> float:
    parsed_row_count = int(view.row_count)
    parsed_revision = int(view.revision)
    parsed_batch_size = int(view.batch_size_text)
    return float(parsed_row_count) + float(parsed_revision) + float(parsed_batch_size)


@dataclass
class BudgetPreferenceReport:
    """Totals of budget preferences by label."""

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


def build_budget_preference_report(
    title: str,
    items: list[BudgetPreference],
    clock: Clock,
) -> BudgetPreferenceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_load()
        counts[key] = counts.get(key, 0) + 1
    return BudgetPreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def budget_preference_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 20283.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 20283.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_budget_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def budget_preference_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def normalize_budget_preference_code(code: str) -> str:
    """Puts a budget preference code in its canonical BP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BP-"):
        return clean
    return f"BP-{clean.replace(' ', '-')}"
