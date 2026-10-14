"""Pending consumer lag profiles: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class PendingConsumerLagProfileStatus(StrEnum):
    """Where a pending consumer lag profile is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PendingConsumerLagProfile:
    """The record of a pending consumer lag profile and its current status."""

    code: str
    title: str
    cost: float
    batch_size: int
    country: str
    bytes_scanned: int
    discount: float
    ends_at: int
    quantity: int
    status: PendingConsumerLagProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingConsumerLagProfileStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PendingConsumerLagProfileStatus) -> bool:
        match self.status:
            case PendingConsumerLagProfileStatus.NEW:
                match next_:
                    case PendingConsumerLagProfileStatus.DONE:
                        return True
                return False
            case PendingConsumerLagProfileStatus.QUEUED:
                return next_ == PendingConsumerLagProfileStatus.DONE
            case PendingConsumerLagProfileStatus.RUNNING:
                return next_ == PendingConsumerLagProfileStatus.DONE
            case PendingConsumerLagProfileStatus.DONE:
                return next_ == PendingConsumerLagProfileStatus.FAILED
        return False

    def move_to(self, next_: PendingConsumerLagProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending consumer lag profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_load(self) -> float:
        return round(self.discount * self.cost, 2)

    def copy(self) -> PendingConsumerLagProfile:
        return PendingConsumerLagProfile(
            code=self.code,
            title=self.title,
            cost=self.cost,
            batch_size=self.batch_size,
            country=self.country,
            bytes_scanned=self.bytes_scanned,
            discount=self.discount,
            ends_at=self.ends_at,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_pending_consumer_lag_profile(code: str, title: str) -> PendingConsumerLagProfile:
    """Starts a pending consumer lag profile in status new."""
    return PendingConsumerLagProfile(
        code=code,
        title=title,
        cost=0.0,
        batch_size=0,
        country="",
        bytes_scanned=0,
        discount=0.0,
        ends_at=0,
        quantity=0,
        status=PendingConsumerLagProfileStatus.NEW,
    )


class PendingConsumerLagProfileRule(Protocol):
    """A rule a pending consumer lag profile must pass. Check returns its problems, or none."""

    def check(self, item: PendingConsumerLagProfile) -> list[str]: ...


@dataclass
class PendingConsumerLagProfileCodePrefixRule:
    prefix: str

    def check(self, item: PendingConsumerLagProfile) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingConsumerLagProfileCostRangeRule:
    min: float
    max: float

    def check(self, item: PendingConsumerLagProfile) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingConsumerLagProfileBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: PendingConsumerLagProfile) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class PendingConsumerLagProfileRequiredCountryRule:
    message: str

    def check(self, item: PendingConsumerLagProfile) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingConsumerLagProfileBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: PendingConsumerLagProfile) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingConsumerLagProfileDiscountRangeRule:
    min: float
    max: float

    def check(self, item: PendingConsumerLagProfile) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class PendingConsumerLagProfileValidator:
    """Runs every rule of a pending consumer lag profile."""

    rules: list[PendingConsumerLagProfileRule]

    def validate(self, item: PendingConsumerLagProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingConsumerLagProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingConsumerLagProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_consumer_lag_profile_validator() -> PendingConsumerLagProfileValidator:
    return PendingConsumerLagProfileValidator(
        rules=[PendingConsumerLagProfileCodePrefixRule(prefix="OPS"), PendingConsumerLagProfileCostRangeRule(min=7.8, max=5007.5), PendingConsumerLagProfileBytesScannedRangeRule(min=120, max=1000), PendingConsumerLagProfileRequiredCountryRule(message="pending consumer lag profile needs an entry"), PendingConsumerLagProfileBatchSizeRangeRule(min=80, max=1000), PendingConsumerLagProfileDiscountRangeRule(min=2.6, max=3855.5)],
    )


class PendingConsumerLagProfileStore(Protocol):
    """Keeps pending consumer lag profiles by code."""

    def find(self, code: str) -> PendingConsumerLagProfile | None: ...

    def save(self, item: PendingConsumerLagProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingConsumerLagProfile]: ...


@dataclass
class MemoryPendingConsumerLagProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingConsumerLagProfile]
    order: list[str]

    def find(self, code: str) -> PendingConsumerLagProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingConsumerLagProfile) -> None:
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

    def list(self) -> list[PendingConsumerLagProfile]:
        out: list[PendingConsumerLagProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_consumer_lag_profile_store() -> PendingConsumerLagProfileStore:
    return MemoryPendingConsumerLagProfileStore(items={}, order=[])


@dataclass
class CachedPendingConsumerLagProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingConsumerLagProfileStore
    entries: dict[str, PendingConsumerLagProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingConsumerLagProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingConsumerLagProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingConsumerLagProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingConsumerLagProfile]:
        return self.inner.list()


def new_cached_pending_consumer_lag_profile_store(
    inner: MemoryPendingConsumerLagProfileStore,
    ttl: int,
    clock: Clock,
) -> PendingConsumerLagProfileStore:
    return CachedPendingConsumerLagProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingConsumerLagProfileQuery:
    """Selects pending consumer lag profiles. Empty fields match all."""

    country: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingConsumerLagProfile) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingConsumerLagProfile]) -> list[PendingConsumerLagProfile]:
        matched: list[PendingConsumerLagProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_consumer_lag_profiles(
    store: PendingConsumerLagProfileStore,
    query: PendingConsumerLagProfileQuery,
) -> list[PendingConsumerLagProfile]:
    return query.apply(store.list())


class PendingConsumerLagProfileStep(Protocol):
    """One step of the pending consumer lag profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingConsumerLagProfile, value: float) -> float: ...


@dataclass
class PercentPendingConsumerLagProfileAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingConsumerLagProfile, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PendingConsumerLagProfileDiscountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus discount times {self.weight}"

    def adjust(self, item: PendingConsumerLagProfile, value: float) -> float:
        return value + item.discount * self.weight


@dataclass
class CountryPendingConsumerLagProfileAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: PendingConsumerLagProfile, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredPendingConsumerLagProfileAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingConsumerLagProfile, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapPendingConsumerLagProfileAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingConsumerLagProfile, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingPendingConsumerLagProfileAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingConsumerLagProfile, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PendingConsumerLagProfileEngine:
    """Runs the pending consumer lag profile steps in order and keeps a trace of each."""

    steps: list[PendingConsumerLagProfileStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PendingConsumerLagProfile) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingConsumerLagProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_pending_consumer_lag_profile_engine() -> PendingConsumerLagProfileEngine:
    return PendingConsumerLagProfileEngine(
        steps=[PercentPendingConsumerLagProfileAdjuster(percent=-0.6), PendingConsumerLagProfileDiscountOffsetAdjuster(weight=0.47), CountryPendingConsumerLagProfileAdjuster(factors={"south": 1.03, "retail": 0.91, "east": 1.02}), TieredPendingConsumerLagProfileAdjuster(bounds=[4425.0, 4742.0, 7791.0, 8104.0], rates=[0.89, 0.94, 1.02, 0.99]), CapPendingConsumerLagProfileAdjuster(cap=44423.0), RoundingPendingConsumerLagProfileAdjuster(step=0.1)],
        trace=[],
        floor=2.5,
        ceiling=88569.7,
    )


@dataclass
class PendingConsumerLagProfileView:
    """How screens and exports show a pending consumer lag profile."""

    code_text: str
    title: str
    cost: str
    batch_size_text: str
    country_text: str
    bytes_scanned_text: str
    discount: str
    ends_at: str
    quantity: str
    status_label: str


def to_pending_consumer_lag_profile_view(item: PendingConsumerLagProfile) -> PendingConsumerLagProfileView:
    return PendingConsumerLagProfileView(
        code_text=item.code,
        title=item.title,
        cost=format(item.cost, ".2f"),
        batch_size_text=str(item.batch_size),
        country_text=truncate(item.country, 120),
        bytes_scanned_text=str(item.bytes_scanned),
        discount=format(item.discount, ".2f"),
        ends_at=str(item.ends_at),
        quantity=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_pending_consumer_lag_profile_views(
    items: list[PendingConsumerLagProfile],
) -> list[PendingConsumerLagProfileView]:
    views: list[PendingConsumerLagProfileView] = []
    for item in items:
        views.append(to_pending_consumer_lag_profile_view(item))
    return views


def sum_pending_consumer_lag_profile_view(view: PendingConsumerLagProfileView) -> float:
    parsed_cost = float(view.cost)
    parsed_batch_size = int(view.batch_size_text)
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    return parsed_cost + float(parsed_batch_size) + float(parsed_bytes_scanned)


def probe_pending_consumer_lag_profile() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-consumer-lag-profile")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_pending_consumer_lag_profile_code(code: str) -> str:
    """Puts a pending consumer lag profile code in its canonical PCLP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PCLP-"):
        return clean
    return f"PCLP-{clean.replace(' ', '-')}"


def merge_pending_consumer_lag_profile_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
