"""Capped training run requests: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class CappedTrainingRunRequestStatus(StrEnum):
    """Where a capped training run request is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CappedTrainingRunRequest:
    """One capped training run request, with what the planners need to act on it."""

    code: str
    title: str
    freshness_hours: int
    maximum: float
    model_id: str
    attributes: dict[str, str]
    owner_team: str
    threshold: float
    country: str
    active: bool
    status: CappedTrainingRunRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedTrainingRunRequestStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CappedTrainingRunRequestStatus) -> bool:
        match self.status:
            case CappedTrainingRunRequestStatus.DRAFT:
                match next_:
                    case CappedTrainingRunRequestStatus.ACTIVE:
                        return True
                return False
            case CappedTrainingRunRequestStatus.PENDING:
                return next_ == CappedTrainingRunRequestStatus.ACTIVE
            case CappedTrainingRunRequestStatus.ACTIVE:
                match next_:
                    case CappedTrainingRunRequestStatus.SUSPENDED:
                        return True
                return False
            case CappedTrainingRunRequestStatus.SUSPENDED:
                match next_:
                    case CappedTrainingRunRequestStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedTrainingRunRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped training run request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_volume(self) -> float:
        return round(self.maximum + float(self.freshness_hours), 2)

    def copy(self) -> CappedTrainingRunRequest:
        return CappedTrainingRunRequest(
            code=self.code,
            title=self.title,
            freshness_hours=self.freshness_hours,
            maximum=self.maximum,
            model_id=self.model_id,
            attributes=self.attributes,
            owner_team=self.owner_team,
            threshold=self.threshold,
            country=self.country,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_capped_training_run_request(code: str, title: str) -> CappedTrainingRunRequest:
    """Starts a capped training run request in status draft."""
    return CappedTrainingRunRequest(
        code=code,
        title=title,
        freshness_hours=0,
        maximum=0.0,
        model_id="",
        attributes={},
        owner_team="",
        threshold=0.0,
        country="",
        active=False,
        status=CappedTrainingRunRequestStatus.DRAFT,
    )


class CappedTrainingRunRequestRule(Protocol):
    """A rule a capped training run request must pass. Check returns its problems, or none."""

    def check(self, item: CappedTrainingRunRequest) -> list[str]: ...


@dataclass
class CappedTrainingRunRequestMaximumRangeRule:
    min: float
    max: float

    def check(self, item: CappedTrainingRunRequest) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedTrainingRunRequestActiveGuardRule:
    limit: int

    def check(self, item: CappedTrainingRunRequest) -> list[str]:
        if item.active and item.freshness_hours > self.limit:
            return [f"freshness hours {item.freshness_hours} exceeds {self.limit} while active"]
        return []


@dataclass
class CappedTrainingRunRequestCodeLengthRule:
    max_length: int

    def check(self, item: CappedTrainingRunRequest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedTrainingRunRequestModelIdLengthRule:
    max_length: int

    def check(self, item: CappedTrainingRunRequest) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedTrainingRunRequestValidator:
    """Runs every rule of a capped training run request."""

    rules: list[CappedTrainingRunRequestRule]

    def validate(self, item: CappedTrainingRunRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedTrainingRunRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedTrainingRunRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_training_run_request_validator() -> CappedTrainingRunRequestValidator:
    return CappedTrainingRunRequestValidator(
        rules=[CappedTrainingRunRequestMaximumRangeRule(min=0.6, max=4490.5), CappedTrainingRunRequestActiveGuardRule(limit=120), CappedTrainingRunRequestCodeLengthRule(max_length=3600), CappedTrainingRunRequestModelIdLengthRule(max_length=16)],
    )


class CappedTrainingRunRequestStore(Protocol):
    """Keeps capped training run requests by code."""

    def find(self, code: str) -> CappedTrainingRunRequest | None: ...

    def save(self, item: CappedTrainingRunRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedTrainingRunRequest]: ...


@dataclass
class MemoryCappedTrainingRunRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedTrainingRunRequest]
    order: list[str]

    def find(self, code: str) -> CappedTrainingRunRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedTrainingRunRequest) -> None:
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

    def list(self) -> list[CappedTrainingRunRequest]:
        out: list[CappedTrainingRunRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_training_run_request_store() -> CappedTrainingRunRequestStore:
    return MemoryCappedTrainingRunRequestStore(items={}, order=[])


@dataclass
class CachedCappedTrainingRunRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedTrainingRunRequestStore
    entries: dict[str, CappedTrainingRunRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedTrainingRunRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedTrainingRunRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedTrainingRunRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedTrainingRunRequest]:
        return self.inner.list()


def new_cached_capped_training_run_request_store(
    inner: MemoryCappedTrainingRunRequestStore,
    ttl: int,
    clock: Clock,
) -> CappedTrainingRunRequestStore:
    return CachedCappedTrainingRunRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedTrainingRunRequestQuery:
    """Selects capped training run requests. Empty fields match all."""

    owner_team: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedTrainingRunRequest) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedTrainingRunRequest]) -> list[CappedTrainingRunRequest]:
        matched: list[CappedTrainingRunRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_training_run_requests(
    store: CappedTrainingRunRequestStore,
    query: CappedTrainingRunRequestQuery,
) -> list[CappedTrainingRunRequest]:
    return query.apply(store.list())


class CappedTrainingRunRequestFactor(Protocol):
    """One step of the capped training run request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedTrainingRunRequest, value: float) -> float: ...


@dataclass
class MinimumCappedTrainingRunRequestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedTrainingRunRequest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class OwnerTeamCappedTrainingRunRequestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: CappedTrainingRunRequest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredCappedTrainingRunRequestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedTrainingRunRequest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CappedTrainingRunRequestFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: CappedTrainingRunRequest, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class FlaggedCappedTrainingRunRequestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedTrainingRunRequest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CappedTrainingRunRequestEngine:
    """Runs the capped training run request steps in order and keeps a trace of each."""

    steps: list[CappedTrainingRunRequestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CappedTrainingRunRequest) -> float:
        current = item.projected_volume()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedTrainingRunRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_capped_training_run_request_engine(flags: Registry) -> CappedTrainingRunRequestEngine:
    return CappedTrainingRunRequestEngine(
        steps=[MinimumCappedTrainingRunRequestAdjuster(minimum=22.1), OwnerTeamCappedTrainingRunRequestAdjuster(factors={"retail": 0.98}), TieredCappedTrainingRunRequestAdjuster(bounds=[8673.0, 9043.0], rates=[1.04, 1.18]), CappedTrainingRunRequestFreshnessHoursOffsetAdjuster(weight=1.4), FlaggedCappedTrainingRunRequestAdjuster(flags=flags, flag="capped-training-run-request-default", percent=-2.0)],
        trace=[],
        floor=4.3,
        ceiling=58311.3,
    )


@dataclass
class CappedTrainingRunRequestView:
    """How screens and exports show a capped training run request."""

    code: str
    title: str
    freshness_hours_text: str
    maximum_text: str
    model_id: str
    owner_team: str
    threshold: str
    country: str
    active_text: str
    status_label: str


def to_capped_training_run_request_view(item: CappedTrainingRunRequest) -> CappedTrainingRunRequestView:
    return CappedTrainingRunRequestView(
        code=item.code,
        title=item.title,
        freshness_hours_text=str(item.freshness_hours),
        maximum_text=format(item.maximum, ".2f"),
        model_id=item.model_id,
        owner_team=item.owner_team,
        threshold=format(item.threshold, ".2f"),
        country=item.country,
        active_text=f"{item.active}",
        status_label=f"{item.status}".upper(),
    )


def to_capped_training_run_request_views(
    items: list[CappedTrainingRunRequest],
) -> list[CappedTrainingRunRequestView]:
    views: list[CappedTrainingRunRequestView] = []
    for item in items:
        views.append(to_capped_training_run_request_view(item))
    return views


def sum_capped_training_run_request_view(view: CappedTrainingRunRequestView) -> float:
    parsed_freshness_hours = int(view.freshness_hours_text)
    parsed_maximum = float(view.maximum_text)
    parsed_threshold = float(view.threshold)
    return float(parsed_freshness_hours) + parsed_maximum + parsed_threshold


def capped_training_run_request_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def capped_training_run_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 86713.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 86713.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_capped_training_run_request(score: float) -> str:
    """Names the band a capped training run request score falls in."""
    if score < 36.5:
        return "elevated"
    if score < 87.0:
        return "high"
    if score < 90.2:
        return "critical"
    return "medium"


def probe_capped_training_run_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-training-run-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
