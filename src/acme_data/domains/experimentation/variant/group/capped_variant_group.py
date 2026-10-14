"""Capped variant groups: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class CappedVariantGroupStatus(StrEnum):
    """Where a capped variant group is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CappedVariantGroup:
    """The record of a capped variant group and its current status."""

    code: str
    label: str
    attributes: dict[str, str]
    phone: str
    owner_team: str
    bytes_scanned: int
    archived: bool
    floor_value: float
    external_ref: str
    watermark: int
    job_id: str
    status: CappedVariantGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedVariantGroupStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CappedVariantGroupStatus) -> bool:
        match self.status:
            case CappedVariantGroupStatus.PROPOSED:
                match next_:
                    case CappedVariantGroupStatus.APPROVED | CappedVariantGroupStatus.REJECTED:
                        return True
                return False
            case CappedVariantGroupStatus.APPROVED:
                return next_ == CappedVariantGroupStatus.REJECTED or next_ == CappedVariantGroupStatus.WITHDRAWN
            case CappedVariantGroupStatus.REJECTED:
                match next_:
                    case CappedVariantGroupStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: CappedVariantGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped variant group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_exposure(self) -> float:
        return round(float(self.watermark) + self.floor_value, 2)

    def copy(self) -> CappedVariantGroup:
        return CappedVariantGroup(
            code=self.code,
            label=self.label,
            attributes=self.attributes,
            phone=self.phone,
            owner_team=self.owner_team,
            bytes_scanned=self.bytes_scanned,
            archived=self.archived,
            floor_value=self.floor_value,
            external_ref=self.external_ref,
            watermark=self.watermark,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_capped_variant_group(code: str, label: str) -> CappedVariantGroup:
    """Starts a capped variant group in status proposed."""
    return CappedVariantGroup(
        code=code,
        label=label,
        attributes={},
        phone="",
        owner_team="",
        bytes_scanned=0,
        archived=False,
        floor_value=0.0,
        external_ref="",
        watermark=0,
        job_id="",
        status=CappedVariantGroupStatus.PROPOSED,
    )


class CappedVariantGroupRule(Protocol):
    """A rule a capped variant group must pass. Check returns its problems, or none."""

    def check(self, item: CappedVariantGroup) -> list[str]: ...


@dataclass
class CappedVariantGroupLabelLengthRule:
    max_length: int

    def check(self, item: CappedVariantGroup) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedVariantGroupRequiredLabelRule:
    message: str

    def check(self, item: CappedVariantGroup) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedVariantGroupRequiredCodeRule:
    message: str

    def check(self, item: CappedVariantGroup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedVariantGroupFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: CappedVariantGroup) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedVariantGroupRequiredOwnerTeamRule:
    message: str

    def check(self, item: CappedVariantGroup) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedVariantGroupCodeLengthRule:
    max_length: int

    def check(self, item: CappedVariantGroup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedVariantGroupValidator:
    """Runs every rule of a capped variant group."""

    rules: list[CappedVariantGroupRule]

    def validate(self, item: CappedVariantGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedVariantGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedVariantGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_variant_group_validator() -> CappedVariantGroupValidator:
    return CappedVariantGroupValidator(
        rules=[CappedVariantGroupLabelLengthRule(max_length=16), CappedVariantGroupRequiredLabelRule(message="capped variant group needs a value"), CappedVariantGroupRequiredCodeRule(message="capped variant group needs an entry"), CappedVariantGroupFloorValueRangeRule(min=4.5, max=4518.1), CappedVariantGroupRequiredOwnerTeamRule(message="capped variant group needs this field"), CappedVariantGroupCodeLengthRule(max_length=255)],
    )


class CappedVariantGroupStore(Protocol):
    """Keeps capped variant groups by code."""

    def find(self, code: str) -> CappedVariantGroup | None: ...

    def save(self, item: CappedVariantGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedVariantGroup]: ...


@dataclass
class MemoryCappedVariantGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedVariantGroup]
    order: list[str]

    def find(self, code: str) -> CappedVariantGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedVariantGroup) -> None:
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

    def list(self) -> list[CappedVariantGroup]:
        out: list[CappedVariantGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_variant_group_store() -> CappedVariantGroupStore:
    return MemoryCappedVariantGroupStore(items={}, order=[])


@dataclass
class CachedCappedVariantGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedVariantGroupStore
    entries: dict[str, CappedVariantGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedVariantGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedVariantGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedVariantGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedVariantGroup]:
        return self.inner.list()


def new_cached_capped_variant_group_store(
    inner: MemoryCappedVariantGroupStore,
    ttl: int,
    clock: Clock,
) -> CappedVariantGroupStore:
    return CachedCappedVariantGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedVariantGroupQuery:
    """Selects capped variant groups. Empty fields match all."""

    owner_team: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedVariantGroup) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedVariantGroup]) -> list[CappedVariantGroup]:
        matched: list[CappedVariantGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_variant_groups(
    store: CappedVariantGroupStore,
    query: CappedVariantGroupQuery,
) -> list[CappedVariantGroup]:
    return query.apply(store.list())


class CappedVariantGroupFactor(Protocol):
    """One step of the capped variant group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedVariantGroup, value: float) -> float: ...


@dataclass
class CappedVariantGroupFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: CappedVariantGroup, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class OwnerTeamCappedVariantGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: CappedVariantGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentCappedVariantGroupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedVariantGroup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedCappedVariantGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedVariantGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredCappedVariantGroupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedVariantGroup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CappedVariantGroupEngine:
    """Runs the capped variant group steps in order and keeps a trace of each."""

    steps: list[CappedVariantGroupFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CappedVariantGroup) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[CappedVariantGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_capped_variant_group_engine(flags: Registry) -> CappedVariantGroupEngine:
    return CappedVariantGroupEngine(
        steps=[CappedVariantGroupFloorValueOffsetAdjuster(weight=0.86), OwnerTeamCappedVariantGroupAdjuster(factors={"south": 1.25}), PercentCappedVariantGroupAdjuster(percent=20.2), FlaggedCappedVariantGroupAdjuster(flags=flags, flag="capped-variant-group-manual", percent=-2.5), TieredCappedVariantGroupAdjuster(bounds=[4433.0, 7953.0, 8854.0], rates=[0.85, 1.06, 0.83])],
        trace=[],
        floor=2.5,
        ceiling=15634.5,
    )


@dataclass
class CappedVariantGroupView:
    """How screens and exports show a capped variant group."""

    code_text: str
    label: str
    phone: str
    owner_team: str
    bytes_scanned: str
    archived: str
    floor_value: str
    external_ref: str
    watermark: str
    job_id: str
    status_label: str


def to_capped_variant_group_view(item: CappedVariantGroup) -> CappedVariantGroupView:
    return CappedVariantGroupView(
        code_text=truncate(item.code, 120),
        label=truncate(item.label, 40),
        phone=item.phone,
        owner_team=item.owner_team,
        bytes_scanned=str(item.bytes_scanned),
        archived=f"{item.archived}",
        floor_value=format(item.floor_value, ".2f"),
        external_ref=item.external_ref,
        watermark=str(item.watermark),
        job_id=item.job_id,
        status_label=f"{item.status}".upper(),
    )


def to_capped_variant_group_views(items: list[CappedVariantGroup]) -> list[CappedVariantGroupView]:
    views: list[CappedVariantGroupView] = []
    for item in items:
        views.append(to_capped_variant_group_view(item))
    return views


def sum_capped_variant_group_view(view: CappedVariantGroupView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_floor_value = float(view.floor_value)
    parsed_watermark = int(view.watermark)
    return float(parsed_bytes_scanned) + parsed_floor_value + float(parsed_watermark)


@dataclass
class CappedVariantGroupManager:
    """Moves capped variant groups through their life cycle and keeps a journal of what it did."""

    store: CappedVariantGroupStore
    validator: CappedVariantGroupValidator
    clock: Clock
    journal: list[str]
    engine: CappedVariantGroupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped variant group {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedVariantGroupStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped variant group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedVariantGroupStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped variant group {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_capped_variant_group_manager(
    store: CappedVariantGroupStore,
    clock: Clock,
    flags: Registry,
) -> CappedVariantGroupManager:
    return CappedVariantGroupManager(
        store=store,
        validator=default_capped_variant_group_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_variant_group_engine(flags),
    )


def capped_variant_group_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 93508.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 93508.0:
            break
        spent += amount
        accepted += 1
    return accepted


def capped_variant_group_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def capped_variant_group_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def merge_capped_variant_group_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
