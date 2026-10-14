"""Cache entry requests: the record, its validation rules, stores, reports, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.measure.baseline.measure_baseline import measure_baseline_bucket
from acme_data.domains.semantic.measure.baseline.scheduled_measure_baseline import ScheduledMeasureBaseline
from acme_data.domains.semantic.view.allocation.view_allocation import ViewAllocation, classify_view_allocation
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CacheEntryRequestStatus(StrEnum):
    """Where a cache entry request is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class CacheEntryRequest:
    """One cache entry request, with what the planners need to act on it."""

    code: str
    label: str
    maximum: float
    tags: list[str]
    locale: str
    approved: bool
    weight: float
    segment: str
    status: CacheEntryRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CacheEntryRequestStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: CacheEntryRequestStatus) -> bool:
        match self.status:
            case CacheEntryRequestStatus.CREATED:
                return next_ == CacheEntryRequestStatus.VALIDATED or next_ == CacheEntryRequestStatus.RETIRED
            case CacheEntryRequestStatus.VALIDATED:
                match next_:
                    case CacheEntryRequestStatus.PUBLISHED | CacheEntryRequestStatus.RETIRED:
                        return True
                return False
            case CacheEntryRequestStatus.PUBLISHED:
                match next_:
                    case CacheEntryRequestStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: CacheEntryRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cache entry request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_load(self) -> float:
        return round(self.weight + self.maximum, 2)

    def copy(self) -> CacheEntryRequest:
        return CacheEntryRequest(
            code=self.code,
            label=self.label,
            maximum=self.maximum,
            tags=self.tags,
            locale=self.locale,
            approved=self.approved,
            weight=self.weight,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_cache_entry_request(code: str, label: str) -> CacheEntryRequest:
    """Starts a cache entry request in status created."""
    return CacheEntryRequest(
        code=code,
        label=label,
        maximum=0.0,
        tags=[],
        locale="",
        approved=False,
        weight=0.0,
        segment="",
        status=CacheEntryRequestStatus.CREATED,
    )


class CacheEntryRequestRule(Protocol):
    """A rule a cache entry request must pass. Check returns its problems, or none."""

    def check(self, item: CacheEntryRequest) -> list[str]: ...


@dataclass
class CacheEntryRequestRequiredCodeRule:
    message: str

    def check(self, item: CacheEntryRequest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CacheEntryRequestLocaleLengthRule:
    max_length: int

    def check(self, item: CacheEntryRequest) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CacheEntryRequestRequiredSegmentRule:
    message: str

    def check(self, item: CacheEntryRequest) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class CacheEntryRequestApprovedGuardRule:
    limit: float

    def check(self, item: CacheEntryRequest) -> list[str]:
        if item.approved and item.maximum > self.limit:
            return [f"maximum {item.maximum} exceeds {self.limit} while approved"]
        return []


@dataclass
class CacheEntryRequestLabelLengthRule:
    max_length: int

    def check(self, item: CacheEntryRequest) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CacheEntryRequestValidator:
    """Runs every rule of a cache entry request."""

    rules: list[CacheEntryRequestRule]

    def validate(self, item: CacheEntryRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CacheEntryRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CacheEntryRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cache_entry_request_validator() -> CacheEntryRequestValidator:
    return CacheEntryRequestValidator(
        rules=[CacheEntryRequestRequiredCodeRule(message="cache entry request needs this field"), CacheEntryRequestLocaleLengthRule(max_length=16), CacheEntryRequestRequiredSegmentRule(message="cache entry request needs this field"), CacheEntryRequestApprovedGuardRule(limit=6.1), CacheEntryRequestLabelLengthRule(max_length=3600)],
    )


class CacheEntryRequestStore(Protocol):
    """Keeps cache entry requests by code."""

    def find(self, code: str) -> CacheEntryRequest | None: ...

    def save(self, item: CacheEntryRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CacheEntryRequest]: ...


@dataclass
class MemoryCacheEntryRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CacheEntryRequest]
    order: list[str]

    def find(self, code: str) -> CacheEntryRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CacheEntryRequest) -> None:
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

    def list(self) -> list[CacheEntryRequest]:
        out: list[CacheEntryRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cache_entry_request_store() -> CacheEntryRequestStore:
    return MemoryCacheEntryRequestStore(items={}, order=[])


@dataclass
class CachedCacheEntryRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCacheEntryRequestStore
    entries: dict[str, CacheEntryRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CacheEntryRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CacheEntryRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CacheEntryRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CacheEntryRequest]:
        return self.inner.list()


def new_cached_cache_entry_request_store(
    inner: MemoryCacheEntryRequestStore,
    ttl: int,
    clock: Clock,
) -> CacheEntryRequestStore:
    return CachedCacheEntryRequestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CacheEntryRequestQuery:
    """Selects cache entry requests. Empty fields match all."""

    locale: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: CacheEntryRequest) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CacheEntryRequest]) -> list[CacheEntryRequest]:
        matched: list[CacheEntryRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cache_entry_requests(
    store: CacheEntryRequestStore,
    query: CacheEntryRequestQuery,
) -> list[CacheEntryRequest]:
    return query.apply(store.list())


@dataclass
class CacheEntryRequestReport:
    """Totals of cache entry requests by locale."""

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


def build_cache_entry_request_report(
    title: str,
    items: list[CacheEntryRequest],
    clock: Clock,
) -> CacheEntryRequestReport:
    groups: dict[str, list[CacheEntryRequest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CacheEntryRequest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_load()), 2)
        counts[key] = len(members)
    return CacheEntryRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CacheEntryRequestService:
    """Moves cache entry requests through their life cycle and keeps a journal of what it did."""

    store: CacheEntryRequestStore
    validator: CacheEntryRequestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry request {code} not found")
        self.validator.require_valid(item)
        item.move_to(CacheEntryRequestStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CacheEntryRequestStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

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


def new_cache_entry_request_service(store: CacheEntryRequestStore, clock: Clock) -> CacheEntryRequestService:
    return CacheEntryRequestService(
        store=store,
        validator=default_cache_entry_request_validator(),
        clock=clock,
        journal=[],
    )


def probe_cache_entry_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cache-entry-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def cache_entry_request_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def cache_entry_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 29606.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 29606.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_cache_entry_request_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_scheduled_measure_baselines_for_request(items: list[ScheduledMeasureBaseline]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_cache_entry_requests_from_baseline(items: list[ScheduledMeasureBaseline]) -> list[CacheEntryRequest]:
    out: list[CacheEntryRequest] = []
    for item in items:
        derived = new_cache_entry_request(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def split_cache_entry_request(item: CacheEntryRequest) -> str:
    return measure_baseline_bucket(item.weighted_load())


def summarize_view_allocations_for_request(items: list[ViewAllocation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_cache_entry_requests_from_allocation(items: list[ViewAllocation]) -> list[CacheEntryRequest]:
    out: list[CacheEntryRequest] = []
    for item in items:
        derived = new_cache_entry_request(item.code + "-next", item.label())
        out.append(derived)
    return out


def derive_cache_entry_request(item: CacheEntryRequest) -> str:
    return classify_view_allocation(item.weighted_load())
