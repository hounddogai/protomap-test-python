"""Storage tier requests: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StorageTierRequestStatus(StrEnum):
    """Where a storage tier request is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class StorageTierRequest:
    """A storage tier request. Its code is unique within a tenant."""

    code: str
    name: str
    grace_days: int
    sample_rate: float
    limit: int
    active: bool
    status: StorageTierRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StorageTierRequestStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: StorageTierRequestStatus) -> bool:
        match self.status:
            case StorageTierRequestStatus.OPEN:
                return next_ == StorageTierRequestStatus.IN_REVIEW or next_ == StorageTierRequestStatus.RESOLVED
            case StorageTierRequestStatus.IN_REVIEW:
                match next_:
                    case StorageTierRequestStatus.RESOLVED:
                        return True
                return False
            case StorageTierRequestStatus.RESOLVED:
                return next_ == StorageTierRequestStatus.REOPENED or next_ == StorageTierRequestStatus.ARCHIVED
            case StorageTierRequestStatus.REOPENED:
                return next_ == StorageTierRequestStatus.ARCHIVED
        return False

    def move_to(self, next_: StorageTierRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"storage tier request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_volume(self) -> float:
        return round(self.sample_rate - float(self.limit), 2)

    def copy(self) -> StorageTierRequest:
        return StorageTierRequest(
            code=self.code,
            name=self.name,
            grace_days=self.grace_days,
            sample_rate=self.sample_rate,
            limit=self.limit,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_storage_tier_request(code: str, name: str) -> StorageTierRequest:
    """Starts a storage tier request in status open."""
    return StorageTierRequest(
        code=code,
        name=name,
        grace_days=0,
        sample_rate=0.0,
        limit=0,
        active=False,
        status=StorageTierRequestStatus.OPEN,
    )


class StorageTierRequestRule(Protocol):
    """A rule a storage tier request must pass. Check returns its problems, or none."""

    def check(self, item: StorageTierRequest) -> list[str]: ...


@dataclass
class StorageTierRequestGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: StorageTierRequest) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class StorageTierRequestRequiredNameRule:
    message: str

    def check(self, item: StorageTierRequest) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class StorageTierRequestCodeLengthRule:
    max_length: int

    def check(self, item: StorageTierRequest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StorageTierRequestActiveGuardRule:
    limit: int

    def check(self, item: StorageTierRequest) -> list[str]:
        if item.active and item.grace_days > self.limit:
            return [f"grace days {item.grace_days} exceeds {self.limit} while active"]
        return []


@dataclass
class StorageTierRequestAllowedCodeRule:
    allowed: list[str]

    def check(self, item: StorageTierRequest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is unknown"]
        return []


@dataclass
class StorageTierRequestSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: StorageTierRequest) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StorageTierRequestValidator:
    """Runs every rule of a storage tier request."""

    rules: list[StorageTierRequestRule]

    def validate(self, item: StorageTierRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StorageTierRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StorageTierRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_storage_tier_request_validator() -> StorageTierRequestValidator:
    return StorageTierRequestValidator(
        rules=[StorageTierRequestGraceDaysRangeRule(min=16, max=64), StorageTierRequestRequiredNameRule(message="storage tier request needs this field"), StorageTierRequestCodeLengthRule(max_length=86400), StorageTierRequestActiveGuardRule(limit=32), StorageTierRequestAllowedCodeRule(allowed=[]), StorageTierRequestSampleRateRangeRule(min=7.9, max=622.2)],
    )


class StorageTierRequestStore(Protocol):
    """Keeps storage tier requests by code."""

    def find(self, code: str) -> StorageTierRequest | None: ...

    def save(self, item: StorageTierRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StorageTierRequest]: ...


@dataclass
class MemoryStorageTierRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StorageTierRequest]
    order: list[str]

    def find(self, code: str) -> StorageTierRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StorageTierRequest) -> None:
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

    def list(self) -> list[StorageTierRequest]:
        out: list[StorageTierRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_storage_tier_request_store() -> StorageTierRequestStore:
    return MemoryStorageTierRequestStore(items={}, order=[])


@dataclass
class CachedStorageTierRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStorageTierRequestStore
    entries: dict[str, StorageTierRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StorageTierRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StorageTierRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StorageTierRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StorageTierRequest]:
        return self.inner.list()


def new_cached_storage_tier_request_store(
    inner: MemoryStorageTierRequestStore,
    ttl: int,
    clock: Clock,
) -> StorageTierRequestStore:
    return CachedStorageTierRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StorageTierRequestQuery:
    """Selects storage tier requests. Empty fields match all."""

    name: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: StorageTierRequest) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StorageTierRequest]) -> list[StorageTierRequest]:
        matched: list[StorageTierRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_storage_tier_requests(
    store: StorageTierRequestStore,
    query: StorageTierRequestQuery,
) -> list[StorageTierRequest]:
    return query.apply(store.list())


class StorageTierRequestStep(Protocol):
    """One step of the storage tier request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StorageTierRequest, value: float) -> float: ...


@dataclass
class PercentStorageTierRequestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StorageTierRequest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumStorageTierRequestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StorageTierRequest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedStorageTierRequestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StorageTierRequest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StorageTierRequestEngine:
    """Runs the storage tier request steps in order and keeps a trace of each."""

    steps: list[StorageTierRequestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: StorageTierRequest) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StorageTierRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_storage_tier_request_engine(flags: Registry) -> StorageTierRequestEngine:
    return StorageTierRequestEngine(
        steps=[PercentStorageTierRequestAdjuster(percent=24.9), MinimumStorageTierRequestAdjuster(minimum=20.8), FlaggedStorageTierRequestAdjuster(flags=flags, flag="storage-tier-request-global", percent=7.7)],
        trace=[],
        floor=2.5,
        ceiling=12748.5,
    )


@dataclass
class StorageTierRequestView:
    """How screens and exports show a storage tier request."""

    code: str
    name: str
    grace_days: str
    sample_rate_text: str
    limit_text: str
    active: str
    status_label: str


def to_storage_tier_request_view(item: StorageTierRequest) -> StorageTierRequestView:
    return StorageTierRequestView(
        code=item.code,
        name=item.name,
        grace_days=str(item.grace_days),
        sample_rate_text=format(item.sample_rate, ".2f"),
        limit_text=str(item.limit),
        active=f"{item.active}",
        status_label=f"{item.status}".upper(),
    )


def to_storage_tier_request_views(items: list[StorageTierRequest]) -> list[StorageTierRequestView]:
    views: list[StorageTierRequestView] = []
    for item in items:
        views.append(to_storage_tier_request_view(item))
    return views


def sum_storage_tier_request_view(view: StorageTierRequestView) -> float:
    parsed_grace_days = int(view.grace_days)
    parsed_sample_rate = float(view.sample_rate_text)
    parsed_limit = int(view.limit_text)
    return float(parsed_grace_days) + parsed_sample_rate + float(parsed_limit)


@dataclass
class StorageTierRequestReport:
    """Totals of storage tier requests by name."""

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


def build_storage_tier_request_report(
    title: str,
    items: list[StorageTierRequest],
    clock: Clock,
) -> StorageTierRequestReport:
    groups: dict[str, list[StorageTierRequest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StorageTierRequest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return StorageTierRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StorageTierRequestDesk:
    """Moves storage tier requests through their life cycle and keeps a journal of what it did."""

    store: StorageTierRequestStore
    validator: StorageTierRequestValidator
    clock: Clock
    journal: list[str]
    engine: StorageTierRequestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"storage tier request {code} not found")
        self.validator.require_valid(item)
        item.move_to(StorageTierRequestStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"storage tier request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StorageTierRequestStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"storage tier request {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_storage_tier_request_desk(
    store: StorageTierRequestStore,
    clock: Clock,
    flags: Registry,
) -> StorageTierRequestDesk:
    return StorageTierRequestDesk(
        store=store,
        validator=default_storage_tier_request_validator(),
        clock=clock,
        journal=[],
        engine=default_storage_tier_request_engine(flags),
    )


def probe_storage_tier_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("storage-tier-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_storage_tier_request_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def storage_tier_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 3515.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 3515.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_storage_tier_request(score: float) -> str:
    """Names the band a storage tier request score falls in."""
    if score < 12.2:
        return "critical"
    if score < 85.7:
        return "low"
    if score < 92.5:
        return "high"
    return "minimal"
