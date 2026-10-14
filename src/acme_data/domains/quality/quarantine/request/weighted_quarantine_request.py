"""Weighted quarantine requests: the record, its validation rules, stores, views, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.profile.slot.regional_profile_rollup import (
    RegionalProfileRollup,
    classify_regional_profile_rollup,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedQuarantineRequestStatus(StrEnum):
    """Where a weighted quarantine request is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class WeightedQuarantineRequest:
    """A weighted quarantine request. Its code is unique within a tenant."""

    code: str
    name: str
    ratio: float
    floor_value: float
    external_ref: str
    revision: int
    contact_email: str
    status: WeightedQuarantineRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedQuarantineRequestStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: WeightedQuarantineRequestStatus) -> bool:
        match self.status:
            case WeightedQuarantineRequestStatus.OPEN:
                return next_ == WeightedQuarantineRequestStatus.ARCHIVED
            case WeightedQuarantineRequestStatus.IN_REVIEW:
                match next_:
                    case WeightedQuarantineRequestStatus.RESOLVED | WeightedQuarantineRequestStatus.REOPENED:
                        return True
                return False
            case WeightedQuarantineRequestStatus.RESOLVED:
                match next_:
                    case WeightedQuarantineRequestStatus.REOPENED | WeightedQuarantineRequestStatus.ARCHIVED:
                        return True
                return False
            case WeightedQuarantineRequestStatus.REOPENED:
                match next_:
                    case WeightedQuarantineRequestStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedQuarantineRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted quarantine request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def weighted_total(self) -> float:
        return round(self.ratio * float(self.revision), 2)

    def copy(self) -> WeightedQuarantineRequest:
        return WeightedQuarantineRequest(
            code=self.code,
            name=self.name,
            ratio=self.ratio,
            floor_value=self.floor_value,
            external_ref=self.external_ref,
            revision=self.revision,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_weighted_quarantine_request(code: str, name: str) -> WeightedQuarantineRequest:
    """Starts a weighted quarantine request in status open."""
    return WeightedQuarantineRequest(
        code=code,
        name=name,
        ratio=0.0,
        floor_value=0.0,
        external_ref="",
        revision=0,
        contact_email="",
        status=WeightedQuarantineRequestStatus.OPEN,
    )


class WeightedQuarantineRequestRule(Protocol):
    """A rule a weighted quarantine request must pass. Check returns its problems, or none."""

    def check(self, item: WeightedQuarantineRequest) -> list[str]: ...


@dataclass
class WeightedQuarantineRequestRequiredNameRule:
    message: str

    def check(self, item: WeightedQuarantineRequest) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedQuarantineRequestContactEmailLengthRule:
    max_length: int

    def check(self, item: WeightedQuarantineRequest) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedQuarantineRequestExternalRefLengthRule:
    max_length: int

    def check(self, item: WeightedQuarantineRequest) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedQuarantineRequestFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: WeightedQuarantineRequest) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedQuarantineRequestValidator:
    """Runs every rule of a weighted quarantine request."""

    rules: list[WeightedQuarantineRequestRule]

    def validate(self, item: WeightedQuarantineRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedQuarantineRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedQuarantineRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_quarantine_request_validator() -> WeightedQuarantineRequestValidator:
    return WeightedQuarantineRequestValidator(
        rules=[WeightedQuarantineRequestRequiredNameRule(message="weighted quarantine request needs a value"), WeightedQuarantineRequestContactEmailLengthRule(max_length=86400), WeightedQuarantineRequestExternalRefLengthRule(max_length=120), WeightedQuarantineRequestFloorValueRangeRule(min=7.3, max=4821.0)],
    )


class WeightedQuarantineRequestStore(Protocol):
    """Keeps weighted quarantine requests by code."""

    def find(self, code: str) -> WeightedQuarantineRequest | None: ...

    def save(self, item: WeightedQuarantineRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedQuarantineRequest]: ...


@dataclass
class MemoryWeightedQuarantineRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedQuarantineRequest]
    order: list[str]

    def find(self, code: str) -> WeightedQuarantineRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedQuarantineRequest) -> None:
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

    def list(self) -> list[WeightedQuarantineRequest]:
        out: list[WeightedQuarantineRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_quarantine_request_store() -> WeightedQuarantineRequestStore:
    return MemoryWeightedQuarantineRequestStore(items={}, order=[])


@dataclass
class CachedWeightedQuarantineRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedQuarantineRequestStore
    entries: dict[str, WeightedQuarantineRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedQuarantineRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedQuarantineRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedQuarantineRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedQuarantineRequest]:
        return self.inner.list()


def new_cached_weighted_quarantine_request_store(
    inner: MemoryWeightedQuarantineRequestStore,
    ttl: int,
    clock: Clock,
) -> WeightedQuarantineRequestStore:
    return CachedWeightedQuarantineRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedQuarantineRequestQuery:
    """Selects weighted quarantine requests. Empty fields match all."""

    name: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedQuarantineRequest) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedQuarantineRequest]) -> list[WeightedQuarantineRequest]:
        matched: list[WeightedQuarantineRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_quarantine_requests(
    store: WeightedQuarantineRequestStore,
    query: WeightedQuarantineRequestQuery,
) -> list[WeightedQuarantineRequest]:
    return query.apply(store.list())


@dataclass
class WeightedQuarantineRequestView:
    """How screens and exports show a weighted quarantine request."""

    code: str
    name_text: str
    ratio: str
    floor_value: str
    external_ref: str
    revision: str
    contact_email: str
    status_label: str


def to_weighted_quarantine_request_view(item: WeightedQuarantineRequest) -> WeightedQuarantineRequestView:
    return WeightedQuarantineRequestView(
        code=item.code,
        name_text=item.name,
        ratio=format(item.ratio, ".2f"),
        floor_value=format(item.floor_value, ".2f"),
        external_ref=truncate(item.external_ref, 120),
        revision=str(item.revision),
        contact_email=item.contact_email,
        status_label=f"{item.status}".upper(),
    )


def to_weighted_quarantine_request_views(
    items: list[WeightedQuarantineRequest],
) -> list[WeightedQuarantineRequestView]:
    views: list[WeightedQuarantineRequestView] = []
    for item in items:
        views.append(to_weighted_quarantine_request_view(item))
    return views


def sum_weighted_quarantine_request_view(view: WeightedQuarantineRequestView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_floor_value = float(view.floor_value)
    parsed_revision = int(view.revision)
    return parsed_ratio + parsed_floor_value + float(parsed_revision)


@dataclass
class WeightedQuarantineRequestReport:
    """Totals of weighted quarantine requests by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_weighted_quarantine_request_report(
    title: str,
    items: list[WeightedQuarantineRequest],
    clock: Clock,
) -> WeightedQuarantineRequestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return WeightedQuarantineRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class WeightedQuarantineRequestWorkflow:
    """Moves weighted quarantine requests through their life cycle and keeps a journal of what it did."""

    store: WeightedQuarantineRequestStore
    validator: WeightedQuarantineRequestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted quarantine request {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedQuarantineRequestStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted quarantine request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedQuarantineRequestStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_weighted_quarantine_request_workflow(
    store: WeightedQuarantineRequestStore,
    clock: Clock,
) -> WeightedQuarantineRequestWorkflow:
    return WeightedQuarantineRequestWorkflow(
        store=store,
        validator=default_weighted_quarantine_request_validator(),
        clock=clock,
        journal=[],
    )


def weighted_quarantine_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 18629.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 18629.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_weighted_quarantine_request_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_weighted_quarantine_request_code(code: str) -> str:
    """Puts a weighted quarantine request code in its canonical WQR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WQR-"):
        return clean
    return f"WQR-{clean.replace(' ', '-')}"


def weighted_quarantine_request_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_regional_profile_rollups_for_request(items: list[RegionalProfileRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_weighted_quarantine_requests_from_rollup(
    items: list[RegionalProfileRollup],
) -> list[WeightedQuarantineRequest]:
    out: list[WeightedQuarantineRequest] = []
    for item in items:
        derived = new_weighted_quarantine_request(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def settle_weighted_quarantine_request(item: WeightedQuarantineRequest) -> str:
    return classify_regional_profile_rollup(item.weighted_total())
