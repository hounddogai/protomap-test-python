"""Adaptive join path requests: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AdaptiveJoinPathRequestStatus(StrEnum):
    """Where a adaptive join path request is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class AdaptiveJoinPathRequest:
    """A adaptive join path request. Its code is unique within a tenant."""

    code: str
    label: str
    drift: float
    weight: float
    minimum: float
    status: AdaptiveJoinPathRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveJoinPathRequestStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveJoinPathRequestStatus) -> bool:
        match self.status:
            case AdaptiveJoinPathRequestStatus.IDLE:
                match next_:
                    case AdaptiveJoinPathRequestStatus.READY:
                        return True
                return False
            case AdaptiveJoinPathRequestStatus.WARMING:
                match next_:
                    case AdaptiveJoinPathRequestStatus.STOPPED:
                        return True
                return False
            case AdaptiveJoinPathRequestStatus.READY:
                match next_:
                    case AdaptiveJoinPathRequestStatus.DRAINING | AdaptiveJoinPathRequestStatus.STOPPED:
                        return True
                return False
            case AdaptiveJoinPathRequestStatus.DRAINING:
                return next_ == AdaptiveJoinPathRequestStatus.STOPPED
        return False

    def move_to(self, next_: AdaptiveJoinPathRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive join path request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def net_load(self) -> float:
        return round(self.weight + self.drift, 2)

    def copy(self) -> AdaptiveJoinPathRequest:
        return AdaptiveJoinPathRequest(
            code=self.code,
            label=self.label,
            drift=self.drift,
            weight=self.weight,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_adaptive_join_path_request(code: str, label: str) -> AdaptiveJoinPathRequest:
    """Starts a adaptive join path request in status idle."""
    return AdaptiveJoinPathRequest(
        code=code,
        label=label,
        drift=0.0,
        weight=0.0,
        minimum=0.0,
        status=AdaptiveJoinPathRequestStatus.IDLE,
    )


class AdaptiveJoinPathRequestRule(Protocol):
    """A rule a adaptive join path request must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveJoinPathRequest) -> list[str]: ...


@dataclass
class AdaptiveJoinPathRequestWeightRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveJoinPathRequest) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveJoinPathRequestRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveJoinPathRequest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveJoinPathRequestMinimumRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveJoinPathRequest) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveJoinPathRequestAllowedCodeRule:
    allowed: list[str]

    def check(self, item: AdaptiveJoinPathRequest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class AdaptiveJoinPathRequestRequiredLabelRule:
    message: str

    def check(self, item: AdaptiveJoinPathRequest) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveJoinPathRequestDriftRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveJoinPathRequest) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveJoinPathRequestValidator:
    """Runs every rule of a adaptive join path request."""

    rules: list[AdaptiveJoinPathRequestRule]

    def validate(self, item: AdaptiveJoinPathRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveJoinPathRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveJoinPathRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_join_path_request_validator() -> AdaptiveJoinPathRequestValidator:
    return AdaptiveJoinPathRequestValidator(
        rules=[AdaptiveJoinPathRequestWeightRangeRule(min=7.4, max=727.5), AdaptiveJoinPathRequestRequiredCodeRule(message="adaptive join path request needs a value"), AdaptiveJoinPathRequestMinimumRangeRule(min=1.7, max=4552.4), AdaptiveJoinPathRequestAllowedCodeRule(allowed=["batched", "weighted"]), AdaptiveJoinPathRequestRequiredLabelRule(message="adaptive join path request needs a value"), AdaptiveJoinPathRequestDriftRangeRule(min=10.0, max=2803.5)],
    )


class AdaptiveJoinPathRequestStore(Protocol):
    """Keeps adaptive join path requests by code."""

    def find(self, code: str) -> AdaptiveJoinPathRequest | None: ...

    def save(self, item: AdaptiveJoinPathRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveJoinPathRequest]: ...


@dataclass
class MemoryAdaptiveJoinPathRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveJoinPathRequest]
    order: list[str]

    def find(self, code: str) -> AdaptiveJoinPathRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveJoinPathRequest) -> None:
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

    def list(self) -> list[AdaptiveJoinPathRequest]:
        out: list[AdaptiveJoinPathRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_join_path_request_store() -> AdaptiveJoinPathRequestStore:
    return MemoryAdaptiveJoinPathRequestStore(items={}, order=[])


@dataclass
class CachedAdaptiveJoinPathRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveJoinPathRequestStore
    entries: dict[str, AdaptiveJoinPathRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveJoinPathRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveJoinPathRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveJoinPathRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveJoinPathRequest]:
        return self.inner.list()


def new_cached_adaptive_join_path_request_store(
    inner: MemoryAdaptiveJoinPathRequestStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveJoinPathRequestStore:
    return CachedAdaptiveJoinPathRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveJoinPathRequestQuery:
    """Selects adaptive join path requests. Empty fields match all."""

    label: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveJoinPathRequest) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveJoinPathRequest]) -> list[AdaptiveJoinPathRequest]:
        matched: list[AdaptiveJoinPathRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_join_path_requests(
    store: AdaptiveJoinPathRequestStore,
    query: AdaptiveJoinPathRequestQuery,
) -> list[AdaptiveJoinPathRequest]:
    return query.apply(store.list())


@dataclass
class AdaptiveJoinPathRequestReport:
    """Totals of adaptive join path requests by label."""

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


def build_adaptive_join_path_request_report(
    title: str,
    items: list[AdaptiveJoinPathRequest],
    clock: Clock,
) -> AdaptiveJoinPathRequestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_load()
        counts[key] = counts.get(key, 0) + 1
    return AdaptiveJoinPathRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AdaptiveJoinPathRequestCoordinator:
    """Moves adaptive join path requests through their life cycle and keeps a journal of what it did."""

    store: AdaptiveJoinPathRequestStore
    validator: AdaptiveJoinPathRequestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive join path request {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveJoinPathRequestStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive join path request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveJoinPathRequestStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_adaptive_join_path_request_coordinator(
    store: AdaptiveJoinPathRequestStore,
    clock: Clock,
) -> AdaptiveJoinPathRequestCoordinator:
    return AdaptiveJoinPathRequestCoordinator(
        store=store,
        validator=default_adaptive_join_path_request_validator(),
        clock=clock,
        journal=[],
    )


def classify_adaptive_join_path_request(score: float) -> str:
    """Names the band a adaptive join path request score falls in."""
    if score < 12.0:
        return "elevated"
    if score < 29.9:
        return "ok"
    if score < 61.0:
        return "minimal"
    return "critical"


def adaptive_join_path_request_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def adaptive_join_path_request_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
