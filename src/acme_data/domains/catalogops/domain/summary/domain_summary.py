"""Domain summaries: the record, its validation rules, stores, views, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.classification.window.classification_entry import classification_entry_bucket
from acme_data.domains.catalogops.classification.window.classification_group import ClassificationGroup
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class DomainSummaryStatus(StrEnum):
    """Where a domain summary is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class DomainSummary:
    """A domain summary. Its code is unique within a tenant."""

    code: str
    name: str
    dataset_id: str
    unit: str
    accuracy: float
    attributes: dict[str, str]
    status: DomainSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DomainSummaryStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: DomainSummaryStatus) -> bool:
        match self.status:
            case DomainSummaryStatus.IDLE:
                match next_:
                    case DomainSummaryStatus.READY | DomainSummaryStatus.STOPPED:
                        return True
                return False
            case DomainSummaryStatus.WARMING:
                match next_:
                    case DomainSummaryStatus.DRAINING:
                        return True
                return False
            case DomainSummaryStatus.READY:
                match next_:
                    case DomainSummaryStatus.STOPPED:
                        return True
                return False
            case DomainSummaryStatus.DRAINING:
                return next_ == DomainSummaryStatus.STOPPED
        return False

    def move_to(self, next_: DomainSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"domain summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return self.accuracy

    def copy(self) -> DomainSummary:
        return DomainSummary(
            code=self.code,
            name=self.name,
            dataset_id=self.dataset_id,
            unit=self.unit,
            accuracy=self.accuracy,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_domain_summary(code: str, name: str) -> DomainSummary:
    """Starts a domain summary in status idle."""
    return DomainSummary(
        code=code,
        name=name,
        dataset_id="",
        unit="",
        accuracy=0.0,
        attributes={},
        status=DomainSummaryStatus.IDLE,
    )


class DomainSummaryRule(Protocol):
    """A rule a domain summary must pass. Check returns its problems, or none."""

    def check(self, item: DomainSummary) -> list[str]: ...


@dataclass
class DomainSummaryRequiredNameRule:
    message: str

    def check(self, item: DomainSummary) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class DomainSummaryCodePrefixRule:
    prefix: str

    def check(self, item: DomainSummary) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DomainSummaryRequiredUnitRule:
    message: str

    def check(self, item: DomainSummary) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class DomainSummaryCodeLengthRule:
    max_length: int

    def check(self, item: DomainSummary) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DomainSummaryRequiredDatasetIdRule:
    message: str

    def check(self, item: DomainSummary) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class DomainSummaryRequiredCodeRule:
    message: str

    def check(self, item: DomainSummary) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DomainSummaryValidator:
    """Runs every rule of a domain summary."""

    rules: list[DomainSummaryRule]

    def validate(self, item: DomainSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DomainSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DomainSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_domain_summary_validator() -> DomainSummaryValidator:
    return DomainSummaryValidator(
        rules=[DomainSummaryRequiredNameRule(message="domain summary needs an entry"), DomainSummaryCodePrefixRule(prefix="REF"), DomainSummaryRequiredUnitRule(message="domain summary needs an entry"), DomainSummaryCodeLengthRule(max_length=32), DomainSummaryRequiredDatasetIdRule(message="domain summary needs this field"), DomainSummaryRequiredCodeRule(message="domain summary needs an entry")],
    )


class DomainSummaryStore(Protocol):
    """Keeps domain summaries by code."""

    def find(self, code: str) -> DomainSummary | None: ...

    def save(self, item: DomainSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DomainSummary]: ...


@dataclass
class MemoryDomainSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DomainSummary]
    order: list[str]

    def find(self, code: str) -> DomainSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DomainSummary) -> None:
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

    def list(self) -> list[DomainSummary]:
        out: list[DomainSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_domain_summary_store() -> DomainSummaryStore:
    return MemoryDomainSummaryStore(items={}, order=[])


@dataclass
class CachedDomainSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDomainSummaryStore
    entries: dict[str, DomainSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DomainSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DomainSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DomainSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DomainSummary]:
        return self.inner.list()


def new_cached_domain_summary_store(inner: MemoryDomainSummaryStore, ttl: int, clock: Clock) -> DomainSummaryStore:
    return CachedDomainSummaryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DomainSummaryQuery:
    """Selects domain summaries. Empty fields match all."""

    unit: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: DomainSummary) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DomainSummary]) -> list[DomainSummary]:
        matched: list[DomainSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_domain_summaries(store: DomainSummaryStore, query: DomainSummaryQuery) -> list[DomainSummary]:
    return query.apply(store.list())


@dataclass
class DomainSummaryView:
    """How screens and exports show a domain summary."""

    code_text: str
    name_text: str
    dataset_id: str
    unit: str
    accuracy_text: str
    status_label: str


def to_domain_summary_view(item: DomainSummary) -> DomainSummaryView:
    return DomainSummaryView(
        code_text=item.code,
        name_text=item.name,
        dataset_id=truncate(item.dataset_id, 64),
        unit=truncate(item.unit, 40),
        accuracy_text=format(item.accuracy, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_domain_summary_views(items: list[DomainSummary]) -> list[DomainSummaryView]:
    views: list[DomainSummaryView] = []
    for item in items:
        views.append(to_domain_summary_view(item))
    return views


def sum_domain_summary_view(view: DomainSummaryView) -> float:
    parsed_accuracy = float(view.accuracy_text)
    return parsed_accuracy


@dataclass
class DomainSummaryService:
    """Moves domain summaries through their life cycle and keeps a journal of what it did."""

    store: DomainSummaryStore
    validator: DomainSummaryValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"domain summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(DomainSummaryStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"domain summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DomainSummaryStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_domain_summary_service(store: DomainSummaryStore, clock: Clock) -> DomainSummaryService:
    return DomainSummaryService(store=store, validator=default_domain_summary_validator(), clock=clock, journal=[])


def domain_summary_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def domain_summary_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_classification_groups_for_summary(items: list[ClassificationGroup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_domain_summaries_from_group(items: list[ClassificationGroup]) -> list[DomainSummary]:
    out: list[DomainSummary] = []
    for item in items:
        derived = new_domain_summary(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def summarize_domain_summary(item: DomainSummary) -> str:
    return classification_entry_bucket(item.measured_value())
