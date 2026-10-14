"""Regional export groups: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class RegionalExportGroupStatus(StrEnum):
    """Where a regional export group is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RegionalExportGroup:
    """A regional export group as the export team keeps it."""

    code: str
    title: str
    owner_id: str
    description: str
    rate: float
    status: RegionalExportGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalExportGroupStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalExportGroupStatus) -> bool:
        match self.status:
            case RegionalExportGroupStatus.REQUESTED:
                return next_ == RegionalExportGroupStatus.GRANTED or next_ == RegionalExportGroupStatus.REVOKED
            case RegionalExportGroupStatus.GRANTED:
                match next_:
                    case RegionalExportGroupStatus.REVOKED | RegionalExportGroupStatus.EXPIRED:
                        return True
                return False
            case RegionalExportGroupStatus.REVOKED:
                return next_ == RegionalExportGroupStatus.EXPIRED
        return False

    def move_to(self, next_: RegionalExportGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional export group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def measured_value(self) -> float:
        return self.rate

    def copy(self) -> RegionalExportGroup:
        return RegionalExportGroup(
            code=self.code,
            title=self.title,
            owner_id=self.owner_id,
            description=self.description,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_regional_export_group(code: str, title: str) -> RegionalExportGroup:
    """Starts a regional export group in status requested."""
    return RegionalExportGroup(
        code=code,
        title=title,
        owner_id="",
        description="",
        rate=0.0,
        status=RegionalExportGroupStatus.REQUESTED,
    )


class RegionalExportGroupRule(Protocol):
    """A rule a regional export group must pass. Check returns its problems, or none."""

    def check(self, item: RegionalExportGroup) -> list[str]: ...


@dataclass
class RegionalExportGroupCodeLengthRule:
    max_length: int

    def check(self, item: RegionalExportGroup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalExportGroupRequiredOwnerIdRule:
    message: str

    def check(self, item: RegionalExportGroup) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalExportGroupRequiredDescriptionRule:
    message: str

    def check(self, item: RegionalExportGroup) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalExportGroupRequiredTitleRule:
    message: str

    def check(self, item: RegionalExportGroup) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalExportGroupDescriptionLengthRule:
    max_length: int

    def check(self, item: RegionalExportGroup) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalExportGroupRateRangeRule:
    min: float
    max: float

    def check(self, item: RegionalExportGroup) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalExportGroupValidator:
    """Runs every rule of a regional export group."""

    rules: list[RegionalExportGroupRule]

    def validate(self, item: RegionalExportGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalExportGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalExportGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_export_group_validator() -> RegionalExportGroupValidator:
    return RegionalExportGroupValidator(
        rules=[RegionalExportGroupCodeLengthRule(max_length=86400), RegionalExportGroupRequiredOwnerIdRule(message="regional export group needs this field"), RegionalExportGroupRequiredDescriptionRule(message="regional export group needs a value"), RegionalExportGroupRequiredTitleRule(message="regional export group needs an entry"), RegionalExportGroupDescriptionLengthRule(max_length=120), RegionalExportGroupRateRangeRule(min=3.6, max=3797.3)],
    )


class RegionalExportGroupStore(Protocol):
    """Keeps regional export groups by code."""

    def find(self, code: str) -> RegionalExportGroup | None: ...

    def save(self, item: RegionalExportGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalExportGroup]: ...


@dataclass
class MemoryRegionalExportGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalExportGroup]
    order: list[str]

    def find(self, code: str) -> RegionalExportGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalExportGroup) -> None:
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

    def list(self) -> list[RegionalExportGroup]:
        out: list[RegionalExportGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_export_group_store() -> RegionalExportGroupStore:
    return MemoryRegionalExportGroupStore(items={}, order=[])


@dataclass
class CachedRegionalExportGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalExportGroupStore
    entries: dict[str, RegionalExportGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalExportGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalExportGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalExportGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalExportGroup]:
        return self.inner.list()


def new_cached_regional_export_group_store(
    inner: MemoryRegionalExportGroupStore,
    ttl: int,
    clock: Clock,
) -> RegionalExportGroupStore:
    return CachedRegionalExportGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalExportGroupQuery:
    """Selects regional export groups. Empty fields match all."""

    title: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalExportGroup) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalExportGroup]) -> list[RegionalExportGroup]:
        matched: list[RegionalExportGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_export_groups(
    store: RegionalExportGroupStore,
    query: RegionalExportGroupQuery,
) -> list[RegionalExportGroup]:
    return query.apply(store.list())


class RegionalExportGroupAdjuster(Protocol):
    """One step of the regional export group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalExportGroup, value: float) -> float: ...


@dataclass
class CapRegionalExportGroupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalExportGroup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TitleRegionalExportGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: RegionalExportGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedRegionalExportGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalExportGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRegionalExportGroupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalExportGroup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentRegionalExportGroupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalExportGroup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredRegionalExportGroupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalExportGroup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RegionalExportGroupEngine:
    """Runs the regional export group steps in order and keeps a trace of each."""

    steps: list[RegionalExportGroupAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RegionalExportGroup) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalExportGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_regional_export_group_engine(flags: Registry) -> RegionalExportGroupEngine:
    return RegionalExportGroupEngine(
        steps=[CapRegionalExportGroupAdjuster(cap=41912.0), TitleRegionalExportGroupAdjuster(factors={"east": 0.75, "north": 0.84, "south": 0.72}), FlaggedRegionalExportGroupAdjuster(flags=flags, flag="regional-export-group-default", percent=6.0), RoundingRegionalExportGroupAdjuster(step=0.5), PercentRegionalExportGroupAdjuster(percent=-4.5), TieredRegionalExportGroupAdjuster(bounds=[1512.0, 1791.0, 3743.0], rates=[0.94, 1.14, 0.84])],
        trace=[],
        floor=3.9,
        ceiling=93349.7,
    )


@dataclass
class RegionalExportGroupView:
    """How screens and exports show a regional export group."""

    code_text: str
    title: str
    owner_id: str
    description: str
    rate: str
    status_label: str


def to_regional_export_group_view(item: RegionalExportGroup) -> RegionalExportGroupView:
    return RegionalExportGroupView(
        code_text=truncate(item.code, 40),
        title=truncate(item.title, 120),
        owner_id=item.owner_id,
        description=item.description,
        rate=format(item.rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_regional_export_group_views(items: list[RegionalExportGroup]) -> list[RegionalExportGroupView]:
    views: list[RegionalExportGroupView] = []
    for item in items:
        views.append(to_regional_export_group_view(item))
    return views


def sum_regional_export_group_view(view: RegionalExportGroupView) -> float:
    parsed_rate = float(view.rate)
    return parsed_rate


@dataclass
class RegionalExportGroupDesk:
    """Moves regional export groups through their life cycle and keeps a journal of what it did."""

    store: RegionalExportGroupStore
    validator: RegionalExportGroupValidator
    clock: Clock
    journal: list[str]
    engine: RegionalExportGroupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional export group {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalExportGroupStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional export group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalExportGroupStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional export group {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_regional_export_group_desk(
    store: RegionalExportGroupStore,
    clock: Clock,
    flags: Registry,
) -> RegionalExportGroupDesk:
    return RegionalExportGroupDesk(
        store=store,
        validator=default_regional_export_group_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_export_group_engine(flags),
    )


def normalize_regional_export_group_code(code: str) -> str:
    """Puts a regional export group code in its canonical REG- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("REG-"):
        return clean
    return f"REG-{clean.replace(' ', '-')}"


def regional_export_group_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
