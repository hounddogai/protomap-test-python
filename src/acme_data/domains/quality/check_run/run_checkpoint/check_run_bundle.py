"""Check run bundles: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CheckRunBundleStatus(StrEnum):
    """Where a check run bundle is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class CheckRunBundle:
    """A check run bundle as the check run team keeps it."""

    code: str
    label: str
    starts_at: int
    freshness_hours: int
    sequence: int
    row_count: int
    checksum: str
    discount: float
    attributes: dict[str, str]
    schema_version: int
    budget: float
    status: CheckRunBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CheckRunBundleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: CheckRunBundleStatus) -> bool:
        match self.status:
            case CheckRunBundleStatus.PLANNED:
                return next_ == CheckRunBundleStatus.CANCELLED
            case CheckRunBundleStatus.SCHEDULED:
                return next_ == CheckRunBundleStatus.IN_PROGRESS or next_ == CheckRunBundleStatus.COMPLETED
            case CheckRunBundleStatus.IN_PROGRESS:
                match next_:
                    case CheckRunBundleStatus.COMPLETED | CheckRunBundleStatus.CANCELLED:
                        return True
                return False
            case CheckRunBundleStatus.COMPLETED:
                return next_ == CheckRunBundleStatus.CANCELLED
        return False

    def move_to(self, next_: CheckRunBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"check run bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_value(self) -> float:
        return round(self.budget * self.discount, 2)

    def copy(self) -> CheckRunBundle:
        return CheckRunBundle(
            code=self.code,
            label=self.label,
            starts_at=self.starts_at,
            freshness_hours=self.freshness_hours,
            sequence=self.sequence,
            row_count=self.row_count,
            checksum=self.checksum,
            discount=self.discount,
            attributes=self.attributes,
            schema_version=self.schema_version,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_check_run_bundle(code: str, label: str) -> CheckRunBundle:
    """Starts a check run bundle in status planned."""
    return CheckRunBundle(
        code=code,
        label=label,
        starts_at=0,
        freshness_hours=0,
        sequence=0,
        row_count=0,
        checksum="",
        discount=0.0,
        attributes={},
        schema_version=0,
        budget=0.0,
        status=CheckRunBundleStatus.PLANNED,
    )


class CheckRunBundleRule(Protocol):
    """A rule a check run bundle must pass. Check returns its problems, or none."""

    def check(self, item: CheckRunBundle) -> list[str]: ...


@dataclass
class CheckRunBundleCodePrefixRule:
    prefix: str

    def check(self, item: CheckRunBundle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CheckRunBundleCodeLengthRule:
    max_length: int

    def check(self, item: CheckRunBundle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CheckRunBundleRequiredChecksumRule:
    message: str

    def check(self, item: CheckRunBundle) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class CheckRunBundleRequiredLabelRule:
    message: str

    def check(self, item: CheckRunBundle) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class CheckRunBundleStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: CheckRunBundle) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class CheckRunBundleValidator:
    """Runs every rule of a check run bundle."""

    rules: list[CheckRunBundleRule]

    def validate(self, item: CheckRunBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CheckRunBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CheckRunBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_check_run_bundle_validator() -> CheckRunBundleValidator:
    return CheckRunBundleValidator(
        rules=[CheckRunBundleCodePrefixRule(prefix="Q"), CheckRunBundleCodeLengthRule(max_length=16), CheckRunBundleRequiredChecksumRule(message="check run bundle needs this field"), CheckRunBundleRequiredLabelRule(message="check run bundle needs an entry"), CheckRunBundleStartsAtRangeRule(min=120, max=86400)],
    )


class CheckRunBundleStore(Protocol):
    """Keeps check run bundles by code."""

    def find(self, code: str) -> CheckRunBundle | None: ...

    def save(self, item: CheckRunBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CheckRunBundle]: ...


@dataclass
class MemoryCheckRunBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CheckRunBundle]
    order: list[str]

    def find(self, code: str) -> CheckRunBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CheckRunBundle) -> None:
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

    def list(self) -> list[CheckRunBundle]:
        out: list[CheckRunBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_check_run_bundle_store() -> CheckRunBundleStore:
    return MemoryCheckRunBundleStore(items={}, order=[])


@dataclass
class CachedCheckRunBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCheckRunBundleStore
    entries: dict[str, CheckRunBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CheckRunBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CheckRunBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CheckRunBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CheckRunBundle]:
        return self.inner.list()


def new_cached_check_run_bundle_store(
    inner: MemoryCheckRunBundleStore,
    ttl: int,
    clock: Clock,
) -> CheckRunBundleStore:
    return CachedCheckRunBundleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CheckRunBundleQuery:
    """Selects check run bundles. Empty fields match all."""

    label: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: CheckRunBundle) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CheckRunBundle]) -> list[CheckRunBundle]:
        matched: list[CheckRunBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_check_run_bundles(store: CheckRunBundleStore, query: CheckRunBundleQuery) -> list[CheckRunBundle]:
    return query.apply(store.list())


@dataclass
class CheckRunBundleView:
    """How screens and exports show a check run bundle."""

    code: str
    label: str
    starts_at_text: str
    freshness_hours: str
    sequence_text: str
    row_count: str
    checksum_text: str
    discount: str
    schema_version: str
    budget_text: str
    status_label: str


def to_check_run_bundle_view(item: CheckRunBundle) -> CheckRunBundleView:
    return CheckRunBundleView(
        code=item.code,
        label=item.label,
        starts_at_text=str(item.starts_at),
        freshness_hours=str(item.freshness_hours),
        sequence_text=str(item.sequence),
        row_count=str(item.row_count),
        checksum_text=item.checksum,
        discount=format(item.discount, ".2f"),
        schema_version=str(item.schema_version),
        budget_text=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_check_run_bundle_views(items: list[CheckRunBundle]) -> list[CheckRunBundleView]:
    views: list[CheckRunBundleView] = []
    for item in items:
        views.append(to_check_run_bundle_view(item))
    return views


def sum_check_run_bundle_view(view: CheckRunBundleView) -> float:
    parsed_starts_at = int(view.starts_at_text)
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_sequence = int(view.sequence_text)
    return float(parsed_starts_at) + float(parsed_freshness_hours) + float(parsed_sequence)


@dataclass
class CheckRunBundleReport:
    """Totals of check run bundles by label."""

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


def build_check_run_bundle_report(title: str, items: list[CheckRunBundle], clock: Clock) -> CheckRunBundleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return CheckRunBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CheckRunBundleDesk:
    """Moves check run bundles through their life cycle and keeps a journal of what it did."""

    store: CheckRunBundleStore
    validator: CheckRunBundleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"check run bundle {code} not found")
        self.validator.require_valid(item)
        item.move_to(CheckRunBundleStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"check run bundle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CheckRunBundleStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_check_run_bundle_desk(store: CheckRunBundleStore, clock: Clock) -> CheckRunBundleDesk:
    return CheckRunBundleDesk(store=store, validator=default_check_run_bundle_validator(), clock=clock, journal=[])


def probe_check_run_bundle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("check-run-bundle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def check_run_bundle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.09
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
