"""Primary profile requests: the record, its validation rules, stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryProfileRequestStatus(StrEnum):
    """Where a primary profile request is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PrimaryProfileRequest:
    """A primary profile request as the profile team keeps it."""

    code: str
    title: str
    null_ratio: float
    quantity: int
    schema_version: int
    segment: str
    pinned: bool
    status: PrimaryProfileRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryProfileRequestStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PrimaryProfileRequestStatus) -> bool:
        match self.status:
            case PrimaryProfileRequestStatus.PROPOSED:
                return next_ == PrimaryProfileRequestStatus.REJECTED or next_ == PrimaryProfileRequestStatus.WITHDRAWN
            case PrimaryProfileRequestStatus.APPROVED:
                match next_:
                    case PrimaryProfileRequestStatus.WITHDRAWN:
                        return True
                return False
            case PrimaryProfileRequestStatus.REJECTED:
                match next_:
                    case PrimaryProfileRequestStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryProfileRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary profile request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def net_total(self) -> float:
        return round(float(self.quantity) - self.null_ratio, 2)

    def copy(self) -> PrimaryProfileRequest:
        return PrimaryProfileRequest(
            code=self.code,
            title=self.title,
            null_ratio=self.null_ratio,
            quantity=self.quantity,
            schema_version=self.schema_version,
            segment=self.segment,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_primary_profile_request(code: str, title: str) -> PrimaryProfileRequest:
    """Starts a primary profile request in status proposed."""
    return PrimaryProfileRequest(
        code=code,
        title=title,
        null_ratio=0.0,
        quantity=0,
        schema_version=0,
        segment="",
        pinned=False,
        status=PrimaryProfileRequestStatus.PROPOSED,
    )


class PrimaryProfileRequestRule(Protocol):
    """A rule a primary profile request must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryProfileRequest) -> list[str]: ...


@dataclass
class PrimaryProfileRequestRequiredSegmentRule:
    message: str

    def check(self, item: PrimaryProfileRequest) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryProfileRequestCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryProfileRequest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryProfileRequestSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryProfileRequest) -> list[str]:
        value = item.schema_version
        if value < self.min or value > self.max:
            return [f"schema version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryProfileRequestNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryProfileRequest) -> list[str]:
        value = item.null_ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"null ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"null ratio {value} is above {self.max}")
        return problems


@dataclass
class PrimaryProfileRequestCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryProfileRequest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryProfileRequestValidator:
    """Runs every rule of a primary profile request."""

    rules: list[PrimaryProfileRequestRule]

    def validate(self, item: PrimaryProfileRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryProfileRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryProfileRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_profile_request_validator() -> PrimaryProfileRequestValidator:
    return PrimaryProfileRequestValidator(
        rules=[PrimaryProfileRequestRequiredSegmentRule(message="primary profile request needs an entry"), PrimaryProfileRequestCodeLengthRule(max_length=32), PrimaryProfileRequestSchemaVersionRangeRule(min=120, max=1000), PrimaryProfileRequestNullRatioRangeRule(min=6.3, max=3784.3), PrimaryProfileRequestCodePrefixRule(prefix="ACM")],
    )


class PrimaryProfileRequestStore(Protocol):
    """Keeps primary profile requests by code."""

    def find(self, code: str) -> PrimaryProfileRequest | None: ...

    def save(self, item: PrimaryProfileRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryProfileRequest]: ...


@dataclass
class MemoryPrimaryProfileRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryProfileRequest]
    order: list[str]

    def find(self, code: str) -> PrimaryProfileRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryProfileRequest) -> None:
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

    def list(self) -> list[PrimaryProfileRequest]:
        out: list[PrimaryProfileRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_profile_request_store() -> PrimaryProfileRequestStore:
    return MemoryPrimaryProfileRequestStore(items={}, order=[])


@dataclass
class CachedPrimaryProfileRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryProfileRequestStore
    entries: dict[str, PrimaryProfileRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryProfileRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryProfileRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryProfileRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryProfileRequest]:
        return self.inner.list()


def new_cached_primary_profile_request_store(
    inner: MemoryPrimaryProfileRequestStore,
    ttl: int,
    clock: Clock,
) -> PrimaryProfileRequestStore:
    return CachedPrimaryProfileRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryProfileRequestQuery:
    """Selects primary profile requests. Empty fields match all."""

    segment: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryProfileRequest) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryProfileRequest]) -> list[PrimaryProfileRequest]:
        matched: list[PrimaryProfileRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_profile_requests(
    store: PrimaryProfileRequestStore,
    query: PrimaryProfileRequestQuery,
) -> list[PrimaryProfileRequest]:
    return query.apply(store.list())


@dataclass
class PrimaryProfileRequestReport:
    """Totals of primary profile requests by segment."""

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


def build_primary_profile_request_report(
    title: str,
    items: list[PrimaryProfileRequest],
    clock: Clock,
) -> PrimaryProfileRequestReport:
    groups: dict[str, list[PrimaryProfileRequest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryProfileRequest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_total()), 2)
        counts[key] = len(members)
    return PrimaryProfileRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_primary_profile_request_code(code: str) -> str:
    """Puts a primary profile request code in its canonical PPR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PPR-"):
        return clean
    return f"PPR-{clean.replace(' ', '-')}"


def primary_profile_request_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.56
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
