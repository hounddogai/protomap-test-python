"""Check run reservations: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class CheckRunReservationStatus(StrEnum):
    """Where a check run reservation is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CheckRunReservation:
    """One check run reservation, with what the planners need to act on it."""

    code: str
    title: str
    channel: str
    description: str
    active: bool
    owner_id: str
    retries: int
    model_id: str
    status: CheckRunReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CheckRunReservationStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CheckRunReservationStatus) -> bool:
        match self.status:
            case CheckRunReservationStatus.DRAFT:
                match next_:
                    case CheckRunReservationStatus.ACTIVE | CheckRunReservationStatus.SUSPENDED:
                        return True
                return False
            case CheckRunReservationStatus.PENDING:
                match next_:
                    case CheckRunReservationStatus.ACTIVE:
                        return True
                return False
            case CheckRunReservationStatus.ACTIVE:
                return next_ == CheckRunReservationStatus.SUSPENDED or next_ == CheckRunReservationStatus.CLOSED
            case CheckRunReservationStatus.SUSPENDED:
                return next_ == CheckRunReservationStatus.CLOSED
        return False

    def move_to(self, next_: CheckRunReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"check run reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def measured_value(self) -> float:
        return float(self.retries)

    def copy(self) -> CheckRunReservation:
        return CheckRunReservation(
            code=self.code,
            title=self.title,
            channel=self.channel,
            description=self.description,
            active=self.active,
            owner_id=self.owner_id,
            retries=self.retries,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_check_run_reservation(code: str, title: str) -> CheckRunReservation:
    """Starts a check run reservation in status draft."""
    return CheckRunReservation(
        code=code,
        title=title,
        channel="",
        description="",
        active=False,
        owner_id="",
        retries=0,
        model_id="",
        status=CheckRunReservationStatus.DRAFT,
    )


class CheckRunReservationRule(Protocol):
    """A rule a check run reservation must pass. Check returns its problems, or none."""

    def check(self, item: CheckRunReservation) -> list[str]: ...


@dataclass
class CheckRunReservationRequiredChannelRule:
    message: str

    def check(self, item: CheckRunReservation) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class CheckRunReservationCodePrefixRule:
    prefix: str

    def check(self, item: CheckRunReservation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CheckRunReservationDescriptionLengthRule:
    max_length: int

    def check(self, item: CheckRunReservation) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CheckRunReservationActiveGuardRule:
    limit: int

    def check(self, item: CheckRunReservation) -> list[str]:
        if item.active and item.retries > self.limit:
            return [f"retries {item.retries} exceeds {self.limit} while active"]
        return []


@dataclass
class CheckRunReservationRequiredCodeRule:
    message: str

    def check(self, item: CheckRunReservation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CheckRunReservationTitleLengthRule:
    max_length: int

    def check(self, item: CheckRunReservation) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CheckRunReservationValidator:
    """Runs every rule of a check run reservation."""

    rules: list[CheckRunReservationRule]

    def validate(self, item: CheckRunReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CheckRunReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CheckRunReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_check_run_reservation_validator() -> CheckRunReservationValidator:
    return CheckRunReservationValidator(
        rules=[CheckRunReservationRequiredChannelRule(message="check run reservation needs an entry"), CheckRunReservationCodePrefixRule(prefix="X"), CheckRunReservationDescriptionLengthRule(max_length=255), CheckRunReservationActiveGuardRule(limit=64), CheckRunReservationRequiredCodeRule(message="check run reservation needs this field"), CheckRunReservationTitleLengthRule(max_length=86400)],
    )


class CheckRunReservationStore(Protocol):
    """Keeps check run reservations by code."""

    def find(self, code: str) -> CheckRunReservation | None: ...

    def save(self, item: CheckRunReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CheckRunReservation]: ...


@dataclass
class MemoryCheckRunReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CheckRunReservation]
    order: list[str]

    def find(self, code: str) -> CheckRunReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CheckRunReservation) -> None:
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

    def list(self) -> list[CheckRunReservation]:
        out: list[CheckRunReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_check_run_reservation_store() -> CheckRunReservationStore:
    return MemoryCheckRunReservationStore(items={}, order=[])


@dataclass
class CachedCheckRunReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCheckRunReservationStore
    entries: dict[str, CheckRunReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CheckRunReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CheckRunReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CheckRunReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CheckRunReservation]:
        return self.inner.list()


def new_cached_check_run_reservation_store(
    inner: MemoryCheckRunReservationStore,
    ttl: int,
    clock: Clock,
) -> CheckRunReservationStore:
    return CachedCheckRunReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CheckRunReservationQuery:
    """Selects check run reservations. Empty fields match all."""

    channel: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: CheckRunReservation) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CheckRunReservation]) -> list[CheckRunReservation]:
        matched: list[CheckRunReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_check_run_reservations(
    store: CheckRunReservationStore,
    query: CheckRunReservationQuery,
) -> list[CheckRunReservation]:
    return query.apply(store.list())


class CheckRunReservationAdjuster(Protocol):
    """One step of the check run reservation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CheckRunReservation, value: float) -> float: ...


@dataclass
class MinimumCheckRunReservationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CheckRunReservation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedCheckRunReservationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CheckRunReservation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentCheckRunReservationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CheckRunReservation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ChannelCheckRunReservationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: CheckRunReservation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredCheckRunReservationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CheckRunReservation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CheckRunReservationEngine:
    """Runs the check run reservation steps in order and keeps a trace of each."""

    steps: list[CheckRunReservationAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CheckRunReservation) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CheckRunReservation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_check_run_reservation_engine(flags: Registry) -> CheckRunReservationEngine:
    return CheckRunReservationEngine(
        steps=[MinimumCheckRunReservationAdjuster(minimum=44.1), FlaggedCheckRunReservationAdjuster(flags=flags, flag="check-run-reservation-capped", percent=4.0), PercentCheckRunReservationAdjuster(percent=21.4), ChannelCheckRunReservationAdjuster(factors={"retail": 0.83, "south": 1.01}), TieredCheckRunReservationAdjuster(bounds=[4285.0, 6200.0], rates=[0.99, 1.19])],
        trace=[],
        floor=3.0,
        ceiling=40989.6,
    )


@dataclass
class CheckRunReservationView:
    """How screens and exports show a check run reservation."""

    code: str
    title_text: str
    channel: str
    description_text: str
    active_text: str
    owner_id: str
    retries_text: str
    model_id_text: str
    status_label: str


def to_check_run_reservation_view(item: CheckRunReservation) -> CheckRunReservationView:
    return CheckRunReservationView(
        code=item.code,
        title_text=item.title,
        channel=truncate(item.channel, 80),
        description_text=item.description,
        active_text=f"{item.active}",
        owner_id=item.owner_id,
        retries_text=str(item.retries),
        model_id_text=item.model_id,
        status_label=f"{item.status}".upper(),
    )


def to_check_run_reservation_views(items: list[CheckRunReservation]) -> list[CheckRunReservationView]:
    views: list[CheckRunReservationView] = []
    for item in items:
        views.append(to_check_run_reservation_view(item))
    return views


def sum_check_run_reservation_view(view: CheckRunReservationView) -> float:
    parsed_retries = int(view.retries_text)
    return float(parsed_retries)


def probe_check_run_reservation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("check-run-reservation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_check_run_reservation_code(code: str) -> str:
    """Puts a check run reservation code in its canonical CRR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CRR-"):
        return clean
    return f"CRR-{clean.replace(' ', '-')}"
