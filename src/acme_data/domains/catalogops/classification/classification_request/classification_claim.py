"""Classification claims: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ClassificationClaimStatus(StrEnum):
    """Where a classification claim is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ClassificationClaim:
    """One classification claim, with what the planners need to act on it."""

    code: str
    label: str
    job_id: str
    threshold: float
    weight: float
    notes: str
    sample_rate: float
    checksum: str
    partition: str
    status: ClassificationClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ClassificationClaimStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ClassificationClaimStatus) -> bool:
        match self.status:
            case ClassificationClaimStatus.PLANNED:
                return next_ == ClassificationClaimStatus.CANCELLED
            case ClassificationClaimStatus.SCHEDULED:
                return next_ == ClassificationClaimStatus.COMPLETED
            case ClassificationClaimStatus.IN_PROGRESS:
                return next_ == ClassificationClaimStatus.COMPLETED
            case ClassificationClaimStatus.COMPLETED:
                return next_ == ClassificationClaimStatus.CANCELLED
        return False

    def move_to(self, next_: ClassificationClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"classification claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def net_total(self) -> float:
        return round(self.weight * self.sample_rate, 2)

    def copy(self) -> ClassificationClaim:
        return ClassificationClaim(
            code=self.code,
            label=self.label,
            job_id=self.job_id,
            threshold=self.threshold,
            weight=self.weight,
            notes=self.notes,
            sample_rate=self.sample_rate,
            checksum=self.checksum,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_classification_claim(code: str, label: str) -> ClassificationClaim:
    """Starts a classification claim in status planned."""
    return ClassificationClaim(
        code=code,
        label=label,
        job_id="",
        threshold=0.0,
        weight=0.0,
        notes="",
        sample_rate=0.0,
        checksum="",
        partition="",
        status=ClassificationClaimStatus.PLANNED,
    )


class ClassificationClaimRule(Protocol):
    """A rule a classification claim must pass. Check returns its problems, or none."""

    def check(self, item: ClassificationClaim) -> list[str]: ...


@dataclass
class ClassificationClaimRequiredLabelRule:
    message: str

    def check(self, item: ClassificationClaim) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ClassificationClaimRequiredJobIdRule:
    message: str

    def check(self, item: ClassificationClaim) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ClassificationClaimRequiredCodeRule:
    message: str

    def check(self, item: ClassificationClaim) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ClassificationClaimLabelLengthRule:
    max_length: int

    def check(self, item: ClassificationClaim) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ClassificationClaimCodeLengthRule:
    max_length: int

    def check(self, item: ClassificationClaim) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ClassificationClaimValidator:
    """Runs every rule of a classification claim."""

    rules: list[ClassificationClaimRule]

    def validate(self, item: ClassificationClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ClassificationClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ClassificationClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_classification_claim_validator() -> ClassificationClaimValidator:
    return ClassificationClaimValidator(
        rules=[ClassificationClaimRequiredLabelRule(message="classification claim needs a value"), ClassificationClaimRequiredJobIdRule(message="classification claim needs an entry"), ClassificationClaimRequiredCodeRule(message="classification claim needs an entry"), ClassificationClaimLabelLengthRule(max_length=80), ClassificationClaimCodeLengthRule(max_length=32)],
    )


class ClassificationClaimStore(Protocol):
    """Keeps classification claims by code."""

    def find(self, code: str) -> ClassificationClaim | None: ...

    def save(self, item: ClassificationClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ClassificationClaim]: ...


@dataclass
class MemoryClassificationClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ClassificationClaim]
    order: list[str]

    def find(self, code: str) -> ClassificationClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ClassificationClaim) -> None:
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

    def list(self) -> list[ClassificationClaim]:
        out: list[ClassificationClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_classification_claim_store() -> ClassificationClaimStore:
    return MemoryClassificationClaimStore(items={}, order=[])


@dataclass
class CachedClassificationClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryClassificationClaimStore
    entries: dict[str, ClassificationClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ClassificationClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ClassificationClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ClassificationClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ClassificationClaim]:
        return self.inner.list()


def new_cached_classification_claim_store(
    inner: MemoryClassificationClaimStore,
    ttl: int,
    clock: Clock,
) -> ClassificationClaimStore:
    return CachedClassificationClaimStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ClassificationClaimQuery:
    """Selects classification claims. Empty fields match all."""

    label: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: ClassificationClaim) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ClassificationClaim]) -> list[ClassificationClaim]:
        matched: list[ClassificationClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_classification_claims(
    store: ClassificationClaimStore,
    query: ClassificationClaimQuery,
) -> list[ClassificationClaim]:
    return query.apply(store.list())


@dataclass
class ClassificationClaimView:
    """How screens and exports show a classification claim."""

    code_text: str
    label: str
    job_id: str
    threshold: str
    weight: str
    notes: str
    sample_rate_text: str
    checksum_text: str
    partition: str
    status_label: str


def to_classification_claim_view(item: ClassificationClaim) -> ClassificationClaimView:
    return ClassificationClaimView(
        code_text=item.code,
        label=truncate(item.label, 64),
        job_id=truncate(item.job_id, 120),
        threshold=format(item.threshold, ".2f"),
        weight=format(item.weight, ".2f"),
        notes=item.notes,
        sample_rate_text=format(item.sample_rate, ".2f"),
        checksum_text=item.checksum,
        partition=item.partition,
        status_label=f"{item.status}".upper(),
    )


def to_classification_claim_views(items: list[ClassificationClaim]) -> list[ClassificationClaimView]:
    views: list[ClassificationClaimView] = []
    for item in items:
        views.append(to_classification_claim_view(item))
    return views


def sum_classification_claim_view(view: ClassificationClaimView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_weight = float(view.weight)
    parsed_sample_rate = float(view.sample_rate_text)
    return parsed_threshold + parsed_weight + parsed_sample_rate


@dataclass
class ClassificationClaimReport:
    """Totals of classification claims by label."""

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


def build_classification_claim_report(
    title: str,
    items: list[ClassificationClaim],
    clock: Clock,
) -> ClassificationClaimReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return ClassificationClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classification_claim_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def merge_classification_claim_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
