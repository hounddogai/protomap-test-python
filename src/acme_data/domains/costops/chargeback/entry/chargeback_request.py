"""Chargeback requests: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ChargebackRequestStatus(StrEnum):
    """Where a chargeback request is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ChargebackRequest:
    """One chargeback request, with what the planners need to act on it."""

    code: str
    title: str
    sample_rate: float
    locale: str
    currency: str
    phone: str
    quantity: int
    threshold: float
    bytes_scanned: int
    approved: bool
    status: ChargebackRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ChargebackRequestStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ChargebackRequestStatus) -> bool:
        match self.status:
            case ChargebackRequestStatus.REQUESTED:
                return next_ == ChargebackRequestStatus.REVOKED or next_ == ChargebackRequestStatus.EXPIRED
            case ChargebackRequestStatus.GRANTED:
                match next_:
                    case ChargebackRequestStatus.REVOKED | ChargebackRequestStatus.EXPIRED:
                        return True
                return False
            case ChargebackRequestStatus.REVOKED:
                return next_ == ChargebackRequestStatus.EXPIRED
        return False

    def move_to(self, next_: ChargebackRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"chargeback request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'chargeback request'} {self.code}"

    def weighted_load(self) -> float:
        return round(float(self.bytes_scanned) - float(self.quantity), 2)

    def copy(self) -> ChargebackRequest:
        return ChargebackRequest(
            code=self.code,
            title=self.title,
            sample_rate=self.sample_rate,
            locale=self.locale,
            currency=self.currency,
            phone=self.phone,
            quantity=self.quantity,
            threshold=self.threshold,
            bytes_scanned=self.bytes_scanned,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_chargeback_request(code: str, title: str) -> ChargebackRequest:
    """Starts a chargeback request in status requested."""
    return ChargebackRequest(
        code=code,
        title=title,
        sample_rate=0.0,
        locale="",
        currency="",
        phone="",
        quantity=0,
        threshold=0.0,
        bytes_scanned=0,
        approved=False,
        status=ChargebackRequestStatus.REQUESTED,
    )


class ChargebackRequestRule(Protocol):
    """A rule a chargeback request must pass. Check returns its problems, or none."""

    def check(self, item: ChargebackRequest) -> list[str]: ...


@dataclass
class ChargebackRequestRequiredLocaleRule:
    message: str

    def check(self, item: ChargebackRequest) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class ChargebackRequestTitleLengthRule:
    max_length: int

    def check(self, item: ChargebackRequest) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ChargebackRequestThresholdRangeRule:
    min: float
    max: float

    def check(self, item: ChargebackRequest) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class ChargebackRequestSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: ChargebackRequest) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ChargebackRequestValidator:
    """Runs every rule of a chargeback request."""

    rules: list[ChargebackRequestRule]

    def validate(self, item: ChargebackRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ChargebackRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ChargebackRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_chargeback_request_validator() -> ChargebackRequestValidator:
    return ChargebackRequestValidator(
        rules=[ChargebackRequestRequiredLocaleRule(message="chargeback request needs this field"), ChargebackRequestTitleLengthRule(max_length=3600), ChargebackRequestThresholdRangeRule(min=6.6, max=4274.2), ChargebackRequestSampleRateRangeRule(min=4.0, max=1091.9)],
    )


class ChargebackRequestStore(Protocol):
    """Keeps chargeback requests by code."""

    def find(self, code: str) -> ChargebackRequest | None: ...

    def save(self, item: ChargebackRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ChargebackRequest]: ...


@dataclass
class MemoryChargebackRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ChargebackRequest]
    order: list[str]

    def find(self, code: str) -> ChargebackRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ChargebackRequest) -> None:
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

    def list(self) -> list[ChargebackRequest]:
        out: list[ChargebackRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_chargeback_request_store() -> ChargebackRequestStore:
    return MemoryChargebackRequestStore(items={}, order=[])


@dataclass
class CachedChargebackRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryChargebackRequestStore
    entries: dict[str, ChargebackRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ChargebackRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ChargebackRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ChargebackRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ChargebackRequest]:
        return self.inner.list()


def new_cached_chargeback_request_store(
    inner: MemoryChargebackRequestStore,
    ttl: int,
    clock: Clock,
) -> ChargebackRequestStore:
    return CachedChargebackRequestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ChargebackRequestQuery:
    """Selects chargeback requests. Empty fields match all."""

    locale: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: ChargebackRequest) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ChargebackRequest]) -> list[ChargebackRequest]:
        matched: list[ChargebackRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_chargeback_requests(
    store: ChargebackRequestStore,
    query: ChargebackRequestQuery,
) -> list[ChargebackRequest]:
    return query.apply(store.list())


@dataclass
class ChargebackRequestReport:
    """Totals of chargeback requests by locale."""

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


def build_chargeback_request_report(
    title: str,
    items: list[ChargebackRequest],
    clock: Clock,
) -> ChargebackRequestReport:
    groups: dict[str, list[ChargebackRequest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ChargebackRequest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_load()), 2)
        counts[key] = len(members)
    return ChargebackRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ChargebackRequestWorkflow:
    """Moves chargeback requests through their life cycle and keeps a journal of what it did."""

    store: ChargebackRequestStore
    validator: ChargebackRequestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"chargeback request {code} not found")
        self.validator.require_valid(item)
        item.move_to(ChargebackRequestStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"chargeback request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ChargebackRequestStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_chargeback_request_workflow(store: ChargebackRequestStore, clock: Clock) -> ChargebackRequestWorkflow:
    return ChargebackRequestWorkflow(
        store=store,
        validator=default_chargeback_request_validator(),
        clock=clock,
        journal=[],
    )


def normalize_chargeback_request_code(code: str) -> str:
    """Puts a chargeback request code in its canonical CR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CR-"):
        return clean
    return f"CR-{clean.replace(' ', '-')}"


def chargeback_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 79074.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 79074.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_chargeback_request_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
