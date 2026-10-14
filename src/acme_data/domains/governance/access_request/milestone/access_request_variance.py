"""Access request variances: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.purpose.checkpoint.purpose_digest import purpose_digest_bucket
from acme_data.domains.governance.purpose.checkpoint.purpose_review import PurposeReview
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AccessRequestVarianceStatus(StrEnum):
    """Where a access request variance is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class AccessRequestVariance:
    """A access request variance as the access request team keeps it."""

    code: str
    title: str
    phone: str
    minimum: float
    name: str
    batch_size: int
    owner_id: str
    locale: str
    threshold: float
    amount: float
    bytes_scanned: int
    status: AccessRequestVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AccessRequestVarianceStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: AccessRequestVarianceStatus) -> bool:
        match self.status:
            case AccessRequestVarianceStatus.PLANNED:
                match next_:
                    case AccessRequestVarianceStatus.IN_PROGRESS:
                        return True
                return False
            case AccessRequestVarianceStatus.SCHEDULED:
                match next_:
                    case AccessRequestVarianceStatus.CANCELLED:
                        return True
                return False
            case AccessRequestVarianceStatus.IN_PROGRESS:
                return next_ == AccessRequestVarianceStatus.COMPLETED or next_ == AccessRequestVarianceStatus.CANCELLED
            case AccessRequestVarianceStatus.COMPLETED:
                return next_ == AccessRequestVarianceStatus.CANCELLED
        return False

    def move_to(self, next_: AccessRequestVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"access request variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'access request variance'} {self.code}"

    def projected_total(self) -> float:
        return round(self.threshold - float(self.batch_size), 2)

    def copy(self) -> AccessRequestVariance:
        return AccessRequestVariance(
            code=self.code,
            title=self.title,
            phone=self.phone,
            minimum=self.minimum,
            name=self.name,
            batch_size=self.batch_size,
            owner_id=self.owner_id,
            locale=self.locale,
            threshold=self.threshold,
            amount=self.amount,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_access_request_variance(code: str, title: str) -> AccessRequestVariance:
    """Starts a access request variance in status planned."""
    return AccessRequestVariance(
        code=code,
        title=title,
        phone="",
        minimum=0.0,
        name="",
        batch_size=0,
        owner_id="",
        locale="",
        threshold=0.0,
        amount=0.0,
        bytes_scanned=0,
        status=AccessRequestVarianceStatus.PLANNED,
    )


class AccessRequestVarianceRule(Protocol):
    """A rule a access request variance must pass. Check returns its problems, or none."""

    def check(self, item: AccessRequestVariance) -> list[str]: ...


@dataclass
class AccessRequestVarianceNameLengthRule:
    max_length: int

    def check(self, item: AccessRequestVariance) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AccessRequestVarianceMinimumRangeRule:
    min: float
    max: float

    def check(self, item: AccessRequestVariance) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AccessRequestVarianceRequiredNameRule:
    message: str

    def check(self, item: AccessRequestVariance) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class AccessRequestVarianceValidator:
    """Runs every rule of a access request variance."""

    rules: list[AccessRequestVarianceRule]

    def validate(self, item: AccessRequestVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AccessRequestVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AccessRequestVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_access_request_variance_validator() -> AccessRequestVarianceValidator:
    return AccessRequestVarianceValidator(
        rules=[AccessRequestVarianceNameLengthRule(max_length=64), AccessRequestVarianceMinimumRangeRule(min=3.5, max=2894.1), AccessRequestVarianceRequiredNameRule(message="access request variance needs a value")],
    )


class AccessRequestVarianceStore(Protocol):
    """Keeps access request variances by code."""

    def find(self, code: str) -> AccessRequestVariance | None: ...

    def save(self, item: AccessRequestVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AccessRequestVariance]: ...


@dataclass
class MemoryAccessRequestVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AccessRequestVariance]
    order: list[str]

    def find(self, code: str) -> AccessRequestVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AccessRequestVariance) -> None:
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

    def list(self) -> list[AccessRequestVariance]:
        out: list[AccessRequestVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_access_request_variance_store() -> AccessRequestVarianceStore:
    return MemoryAccessRequestVarianceStore(items={}, order=[])


@dataclass
class CachedAccessRequestVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAccessRequestVarianceStore
    entries: dict[str, AccessRequestVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AccessRequestVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AccessRequestVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AccessRequestVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AccessRequestVariance]:
        return self.inner.list()


def new_cached_access_request_variance_store(
    inner: MemoryAccessRequestVarianceStore,
    ttl: int,
    clock: Clock,
) -> AccessRequestVarianceStore:
    return CachedAccessRequestVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AccessRequestVarianceQuery:
    """Selects access request variances. Empty fields match all."""

    locale: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: AccessRequestVariance) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AccessRequestVariance]) -> list[AccessRequestVariance]:
        matched: list[AccessRequestVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_access_request_variances(
    store: AccessRequestVarianceStore,
    query: AccessRequestVarianceQuery,
) -> list[AccessRequestVariance]:
    return query.apply(store.list())


@dataclass
class AccessRequestVarianceView:
    """How screens and exports show a access request variance."""

    code: str
    title_text: str
    phone: str
    minimum_text: str
    name: str
    batch_size: str
    owner_id: str
    locale: str
    threshold_text: str
    amount: str
    bytes_scanned: str
    status_label: str


def to_access_request_variance_view(item: AccessRequestVariance) -> AccessRequestVarianceView:
    return AccessRequestVarianceView(
        code=item.code,
        title_text=truncate(item.title, 40),
        phone=item.phone,
        minimum_text=format(item.minimum, ".2f"),
        name=item.name,
        batch_size=str(item.batch_size),
        owner_id=item.owner_id,
        locale=item.locale,
        threshold_text=format(item.threshold, ".2f"),
        amount=format(item.amount, ".2f"),
        bytes_scanned=str(item.bytes_scanned),
        status_label=f"{item.status}".upper(),
    )


def to_access_request_variance_views(items: list[AccessRequestVariance]) -> list[AccessRequestVarianceView]:
    views: list[AccessRequestVarianceView] = []
    for item in items:
        views.append(to_access_request_variance_view(item))
    return views


def sum_access_request_variance_view(view: AccessRequestVarianceView) -> float:
    parsed_minimum = float(view.minimum_text)
    parsed_batch_size = int(view.batch_size)
    parsed_threshold = float(view.threshold_text)
    return parsed_minimum + float(parsed_batch_size) + parsed_threshold


@dataclass
class AccessRequestVarianceReport:
    """Totals of access request variances by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_access_request_variance_report(
    title: str,
    items: list[AccessRequestVariance],
    clock: Clock,
) -> AccessRequestVarianceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return AccessRequestVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AccessRequestVarianceCoordinator:
    """Moves access request variances through their life cycle and keeps a journal of what it did."""

    store: AccessRequestVarianceStore
    validator: AccessRequestVarianceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"access request variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(AccessRequestVarianceStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"access request variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AccessRequestVarianceStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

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


def new_access_request_variance_coordinator(
    store: AccessRequestVarianceStore,
    clock: Clock,
) -> AccessRequestVarianceCoordinator:
    return AccessRequestVarianceCoordinator(
        store=store,
        validator=default_access_request_variance_validator(),
        clock=clock,
        journal=[],
    )


def normalize_access_request_variance_code(code: str) -> str:
    """Puts a access request variance code in its canonical ARV- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ARV-"):
        return clean
    return f"ARV-{clean.replace(' ', '-')}"


def access_request_variance_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 37055.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 37055.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_purpose_reviews_for_variance(items: list[PurposeReview]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_access_request_variances_from_review(items: list[PurposeReview]) -> list[AccessRequestVariance]:
    out: list[AccessRequestVariance] = []
    for item in items:
        derived = new_access_request_variance(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def allocate_access_request_variance(item: AccessRequestVariance) -> str:
    return purpose_digest_bucket(item.projected_total())
