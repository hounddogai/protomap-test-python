"""Profile estimates: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ProfileEstimateStatus(StrEnum):
    """Where a profile estimate is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ProfileEstimate:
    """A profile estimate as the profile team keeps it."""

    code: str
    label: str
    batch_size: int
    revision: int
    channel: str
    phone: str
    region: str
    expires_at: int
    accuracy: float
    rate: float
    discount: float
    status: ProfileEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ProfileEstimateStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ProfileEstimateStatus) -> bool:
        match self.status:
            case ProfileEstimateStatus.NEW:
                match next_:
                    case ProfileEstimateStatus.RUNNING:
                        return True
                return False
            case ProfileEstimateStatus.QUEUED:
                match next_:
                    case ProfileEstimateStatus.RUNNING:
                        return True
                return False
            case ProfileEstimateStatus.RUNNING:
                return next_ == ProfileEstimateStatus.FAILED
            case ProfileEstimateStatus.DONE:
                match next_:
                    case ProfileEstimateStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ProfileEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"profile estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_value(self) -> float:
        return round(float(self.revision) - self.rate, 2)

    def copy(self) -> ProfileEstimate:
        return ProfileEstimate(
            code=self.code,
            label=self.label,
            batch_size=self.batch_size,
            revision=self.revision,
            channel=self.channel,
            phone=self.phone,
            region=self.region,
            expires_at=self.expires_at,
            accuracy=self.accuracy,
            rate=self.rate,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_profile_estimate(code: str, label: str) -> ProfileEstimate:
    """Starts a profile estimate in status new."""
    return ProfileEstimate(
        code=code,
        label=label,
        batch_size=0,
        revision=0,
        channel="",
        phone="",
        region="",
        expires_at=0,
        accuracy=0.0,
        rate=0.0,
        discount=0.0,
        status=ProfileEstimateStatus.NEW,
    )


class ProfileEstimateRule(Protocol):
    """A rule a profile estimate must pass. Check returns its problems, or none."""

    def check(self, item: ProfileEstimate) -> list[str]: ...


@dataclass
class ProfileEstimateChannelLengthRule:
    max_length: int

    def check(self, item: ProfileEstimate) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ProfileEstimatePhoneLengthRule:
    max_length: int

    def check(self, item: ProfileEstimate) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ProfileEstimateAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: ProfileEstimate) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class ProfileEstimateRequiredPhoneRule:
    message: str

    def check(self, item: ProfileEstimate) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class ProfileEstimateCodeLengthRule:
    max_length: int

    def check(self, item: ProfileEstimate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ProfileEstimateRequiredCodeRule:
    message: str

    def check(self, item: ProfileEstimate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ProfileEstimateValidator:
    """Runs every rule of a profile estimate."""

    rules: list[ProfileEstimateRule]

    def validate(self, item: ProfileEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ProfileEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ProfileEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_profile_estimate_validator() -> ProfileEstimateValidator:
    return ProfileEstimateValidator(
        rules=[ProfileEstimateChannelLengthRule(max_length=64), ProfileEstimatePhoneLengthRule(max_length=3600), ProfileEstimateAccuracyRangeRule(min=3.9, max=2688.5), ProfileEstimateRequiredPhoneRule(message="profile estimate needs a value"), ProfileEstimateCodeLengthRule(max_length=80), ProfileEstimateRequiredCodeRule(message="profile estimate needs an entry")],
    )


class ProfileEstimateStore(Protocol):
    """Keeps profile estimates by code."""

    def find(self, code: str) -> ProfileEstimate | None: ...

    def save(self, item: ProfileEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ProfileEstimate]: ...


@dataclass
class MemoryProfileEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ProfileEstimate]
    order: list[str]

    def find(self, code: str) -> ProfileEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ProfileEstimate) -> None:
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

    def list(self) -> list[ProfileEstimate]:
        out: list[ProfileEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_profile_estimate_store() -> ProfileEstimateStore:
    return MemoryProfileEstimateStore(items={}, order=[])


@dataclass
class CachedProfileEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryProfileEstimateStore
    entries: dict[str, ProfileEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ProfileEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ProfileEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ProfileEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ProfileEstimate]:
        return self.inner.list()


def new_cached_profile_estimate_store(
    inner: MemoryProfileEstimateStore,
    ttl: int,
    clock: Clock,
) -> ProfileEstimateStore:
    return CachedProfileEstimateStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ProfileEstimateQuery:
    """Selects profile estimates. Empty fields match all."""

    channel: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: ProfileEstimate) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ProfileEstimate]) -> list[ProfileEstimate]:
        matched: list[ProfileEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_profile_estimates(store: ProfileEstimateStore, query: ProfileEstimateQuery) -> list[ProfileEstimate]:
    return query.apply(store.list())


@dataclass
class ProfileEstimateReport:
    """Totals of profile estimates by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_profile_estimate_report(title: str, items: list[ProfileEstimate], clock: Clock) -> ProfileEstimateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return ProfileEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ProfileEstimateCoordinator:
    """Moves profile estimates through their life cycle and keeps a journal of what it did."""

    store: ProfileEstimateStore
    validator: ProfileEstimateValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"profile estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(ProfileEstimateStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"profile estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ProfileEstimateStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_profile_estimate_coordinator(store: ProfileEstimateStore, clock: Clock) -> ProfileEstimateCoordinator:
    return ProfileEstimateCoordinator(
        store=store,
        validator=default_profile_estimate_validator(),
        clock=clock,
        journal=[],
    )


def probe_profile_estimate() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("profile-estimate")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def profile_estimate_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.77
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
