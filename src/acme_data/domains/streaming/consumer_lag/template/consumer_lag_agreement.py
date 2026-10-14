"""Consumer lag agreements: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ConsumerLagAgreementStatus(StrEnum):
    """Where a consumer lag agreement is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ConsumerLagAgreement:
    """The record of a consumer lag agreement and its current status."""

    code: str
    label: str
    bytes_scanned: int
    checksum: str
    weight: float
    segment: str
    model_id: str
    currency: str
    feature_name: str
    freshness_hours: int
    status: ConsumerLagAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsumerLagAgreementStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ConsumerLagAgreementStatus) -> bool:
        match self.status:
            case ConsumerLagAgreementStatus.PROPOSED:
                match next_:
                    case ConsumerLagAgreementStatus.APPROVED | ConsumerLagAgreementStatus.REJECTED:
                        return True
                return False
            case ConsumerLagAgreementStatus.APPROVED:
                return next_ == ConsumerLagAgreementStatus.REJECTED
            case ConsumerLagAgreementStatus.REJECTED:
                match next_:
                    case ConsumerLagAgreementStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ConsumerLagAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consumer lag agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_exposure(self) -> float:
        return round(float(self.freshness_hours) - float(self.bytes_scanned), 2)

    def copy(self) -> ConsumerLagAgreement:
        return ConsumerLagAgreement(
            code=self.code,
            label=self.label,
            bytes_scanned=self.bytes_scanned,
            checksum=self.checksum,
            weight=self.weight,
            segment=self.segment,
            model_id=self.model_id,
            currency=self.currency,
            feature_name=self.feature_name,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_consumer_lag_agreement(code: str, label: str) -> ConsumerLagAgreement:
    """Starts a consumer lag agreement in status proposed."""
    return ConsumerLagAgreement(
        code=code,
        label=label,
        bytes_scanned=0,
        checksum="",
        weight=0.0,
        segment="",
        model_id="",
        currency="",
        feature_name="",
        freshness_hours=0,
        status=ConsumerLagAgreementStatus.PROPOSED,
    )


class ConsumerLagAgreementRule(Protocol):
    """A rule a consumer lag agreement must pass. Check returns its problems, or none."""

    def check(self, item: ConsumerLagAgreement) -> list[str]: ...


@dataclass
class ConsumerLagAgreementRequiredChecksumRule:
    message: str

    def check(self, item: ConsumerLagAgreement) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsumerLagAgreementRequiredSegmentRule:
    message: str

    def check(self, item: ConsumerLagAgreement) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsumerLagAgreementBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: ConsumerLagAgreement) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class ConsumerLagAgreementRequiredLabelRule:
    message: str

    def check(self, item: ConsumerLagAgreement) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsumerLagAgreementRequiredCodeRule:
    message: str

    def check(self, item: ConsumerLagAgreement) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsumerLagAgreementValidator:
    """Runs every rule of a consumer lag agreement."""

    rules: list[ConsumerLagAgreementRule]

    def validate(self, item: ConsumerLagAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ConsumerLagAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsumerLagAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consumer_lag_agreement_validator() -> ConsumerLagAgreementValidator:
    return ConsumerLagAgreementValidator(
        rules=[ConsumerLagAgreementRequiredChecksumRule(message="consumer lag agreement needs a value"), ConsumerLagAgreementRequiredSegmentRule(message="consumer lag agreement needs an entry"), ConsumerLagAgreementBytesScannedRangeRule(min=32, max=80), ConsumerLagAgreementRequiredLabelRule(message="consumer lag agreement needs an entry"), ConsumerLagAgreementRequiredCodeRule(message="consumer lag agreement needs an entry")],
    )


class ConsumerLagAgreementStore(Protocol):
    """Keeps consumer lag agreements by code."""

    def find(self, code: str) -> ConsumerLagAgreement | None: ...

    def save(self, item: ConsumerLagAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsumerLagAgreement]: ...


@dataclass
class MemoryConsumerLagAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsumerLagAgreement]
    order: list[str]

    def find(self, code: str) -> ConsumerLagAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsumerLagAgreement) -> None:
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

    def list(self) -> list[ConsumerLagAgreement]:
        out: list[ConsumerLagAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consumer_lag_agreement_store() -> ConsumerLagAgreementStore:
    return MemoryConsumerLagAgreementStore(items={}, order=[])


@dataclass
class CachedConsumerLagAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsumerLagAgreementStore
    entries: dict[str, ConsumerLagAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsumerLagAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsumerLagAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsumerLagAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsumerLagAgreement]:
        return self.inner.list()


def new_cached_consumer_lag_agreement_store(
    inner: MemoryConsumerLagAgreementStore,
    ttl: int,
    clock: Clock,
) -> ConsumerLagAgreementStore:
    return CachedConsumerLagAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ConsumerLagAgreementQuery:
    """Selects consumer lag agreements. Empty fields match all."""

    segment: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: ConsumerLagAgreement) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsumerLagAgreement]) -> list[ConsumerLagAgreement]:
        matched: list[ConsumerLagAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consumer_lag_agreements(
    store: ConsumerLagAgreementStore,
    query: ConsumerLagAgreementQuery,
) -> list[ConsumerLagAgreement]:
    return query.apply(store.list())


@dataclass
class ConsumerLagAgreementView:
    """How screens and exports show a consumer lag agreement."""

    code_text: str
    label: str
    bytes_scanned: str
    checksum: str
    weight_text: str
    segment_text: str
    model_id_text: str
    currency: str
    feature_name: str
    freshness_hours_text: str
    status_label: str


def to_consumer_lag_agreement_view(item: ConsumerLagAgreement) -> ConsumerLagAgreementView:
    return ConsumerLagAgreementView(
        code_text=item.code,
        label=item.label,
        bytes_scanned=str(item.bytes_scanned),
        checksum=truncate(item.checksum, 40),
        weight_text=format(item.weight, ".2f"),
        segment_text=item.segment,
        model_id_text=item.model_id,
        currency=item.currency,
        feature_name=truncate(item.feature_name, 64),
        freshness_hours_text=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_consumer_lag_agreement_views(items: list[ConsumerLagAgreement]) -> list[ConsumerLagAgreementView]:
    views: list[ConsumerLagAgreementView] = []
    for item in items:
        views.append(to_consumer_lag_agreement_view(item))
    return views


def sum_consumer_lag_agreement_view(view: ConsumerLagAgreementView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_weight = float(view.weight_text)
    parsed_freshness_hours = int(view.freshness_hours_text)
    return float(parsed_bytes_scanned) + parsed_weight + float(parsed_freshness_hours)


@dataclass
class ConsumerLagAgreementReport:
    """Totals of consumer lag agreements by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_consumer_lag_agreement_report(
    title: str,
    items: list[ConsumerLagAgreement],
    clock: Clock,
) -> ConsumerLagAgreementReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return ConsumerLagAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ConsumerLagAgreementService:
    """Moves consumer lag agreements through their life cycle and keeps a journal of what it did."""

    store: ConsumerLagAgreementStore
    validator: ConsumerLagAgreementValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consumer lag agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(ConsumerLagAgreementStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consumer lag agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ConsumerLagAgreementStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_consumer_lag_agreement_service(
    store: ConsumerLagAgreementStore,
    clock: Clock,
) -> ConsumerLagAgreementService:
    return ConsumerLagAgreementService(
        store=store,
        validator=default_consumer_lag_agreement_validator(),
        clock=clock,
        journal=[],
    )


def consumer_lag_agreement_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.56
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def consumer_lag_agreement_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 72088.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 72088.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_consumer_lag_agreement_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_consumer_lag_agreement_code(code: str) -> str:
    """Puts a consumer lag agreement code in its canonical CLA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CLA-"):
        return clean
    return f"CLA-{clean.replace(' ', '-')}"
