"""Regional cell run profiles: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.snapshot.policy.snapshot_assignment import SnapshotAssignment
from acme_data.domains.notebooks.snapshot.policy.snapshot_policy import normalize_snapshot_policy_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RegionalCellRunProfileStatus(StrEnum):
    """Where a regional cell run profile is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RegionalCellRunProfile:
    """A regional cell run profile as the cell run team keeps it."""

    code: str
    title: str
    channel: str
    column: str
    label: str
    segment: str
    phone: str
    quantity: int
    status: RegionalCellRunProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalCellRunProfileStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RegionalCellRunProfileStatus) -> bool:
        match self.status:
            case RegionalCellRunProfileStatus.PROPOSED:
                return next_ == RegionalCellRunProfileStatus.WITHDRAWN
            case RegionalCellRunProfileStatus.APPROVED:
                match next_:
                    case RegionalCellRunProfileStatus.REJECTED | RegionalCellRunProfileStatus.WITHDRAWN:
                        return True
                return False
            case RegionalCellRunProfileStatus.REJECTED:
                return next_ == RegionalCellRunProfileStatus.WITHDRAWN
        return False

    def move_to(self, next_: RegionalCellRunProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional cell run profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'regional cell run profile'} {self.code}"

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> RegionalCellRunProfile:
        return RegionalCellRunProfile(
            code=self.code,
            title=self.title,
            channel=self.channel,
            column=self.column,
            label=self.label,
            segment=self.segment,
            phone=self.phone,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_regional_cell_run_profile(code: str, title: str) -> RegionalCellRunProfile:
    """Starts a regional cell run profile in status proposed."""
    return RegionalCellRunProfile(
        code=code,
        title=title,
        channel="",
        column="",
        label="",
        segment="",
        phone="",
        quantity=0,
        status=RegionalCellRunProfileStatus.PROPOSED,
    )


class RegionalCellRunProfileRule(Protocol):
    """A rule a regional cell run profile must pass. Check returns its problems, or none."""

    def check(self, item: RegionalCellRunProfile) -> list[str]: ...


@dataclass
class RegionalCellRunProfileRequiredChannelRule:
    message: str

    def check(self, item: RegionalCellRunProfile) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalCellRunProfileRequiredColumnRule:
    message: str

    def check(self, item: RegionalCellRunProfile) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalCellRunProfileQuantityRangeRule:
    min: int
    max: int

    def check(self, item: RegionalCellRunProfile) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class RegionalCellRunProfileRequiredTitleRule:
    message: str

    def check(self, item: RegionalCellRunProfile) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalCellRunProfileRequiredCodeRule:
    message: str

    def check(self, item: RegionalCellRunProfile) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalCellRunProfileValidator:
    """Runs every rule of a regional cell run profile."""

    rules: list[RegionalCellRunProfileRule]

    def validate(self, item: RegionalCellRunProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalCellRunProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalCellRunProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_cell_run_profile_validator() -> RegionalCellRunProfileValidator:
    return RegionalCellRunProfileValidator(
        rules=[RegionalCellRunProfileRequiredChannelRule(message="regional cell run profile needs a value"), RegionalCellRunProfileRequiredColumnRule(message="regional cell run profile needs a value"), RegionalCellRunProfileQuantityRangeRule(min=32, max=255), RegionalCellRunProfileRequiredTitleRule(message="regional cell run profile needs an entry"), RegionalCellRunProfileRequiredCodeRule(message="regional cell run profile needs this field")],
    )


class RegionalCellRunProfileStore(Protocol):
    """Keeps regional cell run profiles by code."""

    def find(self, code: str) -> RegionalCellRunProfile | None: ...

    def save(self, item: RegionalCellRunProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalCellRunProfile]: ...


@dataclass
class MemoryRegionalCellRunProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalCellRunProfile]
    order: list[str]

    def find(self, code: str) -> RegionalCellRunProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalCellRunProfile) -> None:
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

    def list(self) -> list[RegionalCellRunProfile]:
        out: list[RegionalCellRunProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_cell_run_profile_store() -> RegionalCellRunProfileStore:
    return MemoryRegionalCellRunProfileStore(items={}, order=[])


@dataclass
class CachedRegionalCellRunProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalCellRunProfileStore
    entries: dict[str, RegionalCellRunProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalCellRunProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalCellRunProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalCellRunProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalCellRunProfile]:
        return self.inner.list()


def new_cached_regional_cell_run_profile_store(
    inner: MemoryRegionalCellRunProfileStore,
    ttl: int,
    clock: Clock,
) -> RegionalCellRunProfileStore:
    return CachedRegionalCellRunProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalCellRunProfileQuery:
    """Selects regional cell run profiles. Empty fields match all."""

    channel: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalCellRunProfile) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalCellRunProfile]) -> list[RegionalCellRunProfile]:
        matched: list[RegionalCellRunProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_cell_run_profiles(
    store: RegionalCellRunProfileStore,
    query: RegionalCellRunProfileQuery,
) -> list[RegionalCellRunProfile]:
    return query.apply(store.list())


class RegionalCellRunProfileAdjuster(Protocol):
    """One step of the regional cell run profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalCellRunProfile, value: float) -> float: ...


@dataclass
class FlaggedRegionalCellRunProfileAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalCellRunProfile, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredRegionalCellRunProfileAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalCellRunProfile, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumRegionalCellRunProfileAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalCellRunProfile, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RegionalCellRunProfileQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: RegionalCellRunProfile, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class RegionalCellRunProfileEngine:
    """Runs the regional cell run profile steps in order and keeps a trace of each."""

    steps: list[RegionalCellRunProfileAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RegionalCellRunProfile) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalCellRunProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_regional_cell_run_profile_engine(flags: Registry) -> RegionalCellRunProfileEngine:
    return RegionalCellRunProfileEngine(
        steps=[FlaggedRegionalCellRunProfileAdjuster(flags=flags, flag="regional-cell-run-profile-pending", percent=-2.9), TieredRegionalCellRunProfileAdjuster(bounds=[1371.0, 3158.0, 3254.0, 3657.0], rates=[1.18, 1.1, 0.87, 0.88]), MinimumRegionalCellRunProfileAdjuster(minimum=0.2), RegionalCellRunProfileQuantityOffsetAdjuster(weight=0.48)],
        trace=[],
        floor=0.3,
        ceiling=60926.9,
    )


@dataclass
class RegionalCellRunProfileView:
    """How screens and exports show a regional cell run profile."""

    code: str
    title: str
    channel_text: str
    column: str
    label: str
    segment: str
    phone: str
    quantity_text: str
    status_label: str


def to_regional_cell_run_profile_view(item: RegionalCellRunProfile) -> RegionalCellRunProfileView:
    return RegionalCellRunProfileView(
        code=item.code,
        title=item.title,
        channel_text=item.channel,
        column=item.column,
        label=item.label,
        segment=truncate(item.segment, 120),
        phone=item.phone,
        quantity_text=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_regional_cell_run_profile_views(items: list[RegionalCellRunProfile]) -> list[RegionalCellRunProfileView]:
    views: list[RegionalCellRunProfileView] = []
    for item in items:
        views.append(to_regional_cell_run_profile_view(item))
    return views


def sum_regional_cell_run_profile_view(view: RegionalCellRunProfileView) -> float:
    parsed_quantity = int(view.quantity_text)
    return float(parsed_quantity)


@dataclass
class RegionalCellRunProfileCoordinator:
    """Moves regional cell run profiles through their life cycle and keeps a journal of what it did."""

    store: RegionalCellRunProfileStore
    validator: RegionalCellRunProfileValidator
    clock: Clock
    journal: list[str]
    engine: RegionalCellRunProfileEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional cell run profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalCellRunProfileStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional cell run profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalCellRunProfileStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional cell run profile {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_regional_cell_run_profile_coordinator(
    store: RegionalCellRunProfileStore,
    clock: Clock,
    flags: Registry,
) -> RegionalCellRunProfileCoordinator:
    return RegionalCellRunProfileCoordinator(
        store=store,
        validator=default_regional_cell_run_profile_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_cell_run_profile_engine(flags),
    )


def regional_cell_run_profile_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def regional_cell_run_profile_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def probe_regional_cell_run_profile() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-cell-run-profile")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_snapshot_assignments_for_profile(items: list[SnapshotAssignment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_regional_cell_run_profiles_from_assignment(
    items: list[SnapshotAssignment],
) -> list[RegionalCellRunProfile]:
    out: list[RegionalCellRunProfile] = []
    for item in items:
        derived = new_regional_cell_run_profile(item.code + "-copy", item.label())
        out.append(derived)
    return out


def merge_regional_cell_run_profile(item: RegionalCellRunProfile) -> str:
    return normalize_snapshot_policy_code(item.code)
