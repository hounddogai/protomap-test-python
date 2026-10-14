"""Profile items: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.expectation.rollup.expectation_rollup import classify_expectation_rollup
from acme_data.domains.quality.expectation.rollup.strict_expectation_score import StrictExpectationScore
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ProfileItemStatus(StrEnum):
    """Where a profile item is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ProfileItem:
    """One profile item, with what the planners need to act on it."""

    code: str
    title: str
    locale: str
    budget: float
    bytes_scanned: int
    status: ProfileItemStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ProfileItemStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ProfileItemStatus) -> bool:
        match self.status:
            case ProfileItemStatus.PROPOSED:
                match next_:
                    case ProfileItemStatus.APPROVED:
                        return True
                return False
            case ProfileItemStatus.APPROVED:
                return next_ == ProfileItemStatus.WITHDRAWN
            case ProfileItemStatus.REJECTED:
                return next_ == ProfileItemStatus.WITHDRAWN
        return False

    def move_to(self, next_: ProfileItemStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"profile item {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_total(self) -> float:
        return round(self.budget * float(self.bytes_scanned), 2)

    def copy(self) -> ProfileItem:
        return ProfileItem(
            code=self.code,
            title=self.title,
            locale=self.locale,
            budget=self.budget,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_profile_item(code: str, title: str) -> ProfileItem:
    """Starts a profile item in status proposed."""
    return ProfileItem(
        code=code,
        title=title,
        locale="",
        budget=0.0,
        bytes_scanned=0,
        status=ProfileItemStatus.PROPOSED,
    )


class ProfileItemRule(Protocol):
    """A rule a profile item must pass. Check returns its problems, or none."""

    def check(self, item: ProfileItem) -> list[str]: ...


@dataclass
class ProfileItemCodePrefixRule:
    prefix: str

    def check(self, item: ProfileItem) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ProfileItemTitleLengthRule:
    max_length: int

    def check(self, item: ProfileItem) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ProfileItemRequiredCodeRule:
    message: str

    def check(self, item: ProfileItem) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ProfileItemBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: ProfileItem) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ProfileItemValidator:
    """Runs every rule of a profile item."""

    rules: list[ProfileItemRule]

    def validate(self, item: ProfileItem) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ProfileItem) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ProfileItem]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_profile_item_validator() -> ProfileItemValidator:
    return ProfileItemValidator(
        rules=[ProfileItemCodePrefixRule(prefix="ACM"), ProfileItemTitleLengthRule(max_length=255), ProfileItemRequiredCodeRule(message="profile item needs this field"), ProfileItemBytesScannedRangeRule(min=16, max=32)],
    )


class ProfileItemStore(Protocol):
    """Keeps profile items by code."""

    def find(self, code: str) -> ProfileItem | None: ...

    def save(self, item: ProfileItem) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ProfileItem]: ...


@dataclass
class MemoryProfileItemStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ProfileItem]
    order: list[str]

    def find(self, code: str) -> ProfileItem | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ProfileItem) -> None:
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

    def list(self) -> list[ProfileItem]:
        out: list[ProfileItem] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_profile_item_store() -> ProfileItemStore:
    return MemoryProfileItemStore(items={}, order=[])


@dataclass
class CachedProfileItemStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryProfileItemStore
    entries: dict[str, ProfileItem]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ProfileItem | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ProfileItem | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ProfileItem) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ProfileItem]:
        return self.inner.list()


def new_cached_profile_item_store(inner: MemoryProfileItemStore, ttl: int, clock: Clock) -> ProfileItemStore:
    return CachedProfileItemStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ProfileItemQuery:
    """Selects profile items. Empty fields match all."""

    locale: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: ProfileItem) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ProfileItem]) -> list[ProfileItem]:
        matched: list[ProfileItem] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_profile_items(store: ProfileItemStore, query: ProfileItemQuery) -> list[ProfileItem]:
    return query.apply(store.list())


class ProfileItemModifier(Protocol):
    """One step of the profile item calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ProfileItem, value: float) -> float: ...


@dataclass
class RoundingProfileItemAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ProfileItem, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedProfileItemAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ProfileItem, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LocaleProfileItemAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: ProfileItem, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredProfileItemAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ProfileItem, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ProfileItemBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: ProfileItem, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class MinimumProfileItemAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ProfileItem, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ProfileItemEngine:
    """Runs the profile item steps in order and keeps a trace of each."""

    steps: list[ProfileItemModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ProfileItem) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ProfileItem]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_profile_item_engine(flags: Registry) -> ProfileItemEngine:
    return ProfileItemEngine(
        steps=[RoundingProfileItemAdjuster(step=0.1), FlaggedProfileItemAdjuster(flags=flags, flag="profile-item-lenient", percent=3.5), LocaleProfileItemAdjuster(factors={"south": 1.03, "north": 1.35, "west": 1.07}), TieredProfileItemAdjuster(bounds=[5118.0, 6512.0, 8567.0], rates=[0.95, 1.11, 0.98]), ProfileItemBudgetOffsetAdjuster(weight=1.69), MinimumProfileItemAdjuster(minimum=25.4)],
        trace=[],
        floor=5.0,
        ceiling=9028.8,
    )


@dataclass
class ProfileItemView:
    """How screens and exports show a profile item."""

    code: str
    title: str
    locale: str
    budget_text: str
    bytes_scanned: str
    status_label: str


def to_profile_item_view(item: ProfileItem) -> ProfileItemView:
    return ProfileItemView(
        code=truncate(item.code, 64),
        title=truncate(item.title, 64),
        locale=item.locale,
        budget_text=format(item.budget, ".2f"),
        bytes_scanned=str(item.bytes_scanned),
        status_label=f"{item.status}".upper(),
    )


def to_profile_item_views(items: list[ProfileItem]) -> list[ProfileItemView]:
    views: list[ProfileItemView] = []
    for item in items:
        views.append(to_profile_item_view(item))
    return views


def sum_profile_item_view(view: ProfileItemView) -> float:
    parsed_budget = float(view.budget_text)
    parsed_bytes_scanned = int(view.bytes_scanned)
    return parsed_budget + float(parsed_bytes_scanned)


@dataclass
class ProfileItemReport:
    """Totals of profile items by locale."""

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


def build_profile_item_report(title: str, items: list[ProfileItem], clock: Clock) -> ProfileItemReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return ProfileItemReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ProfileItemService:
    """Moves profile items through their life cycle and keeps a journal of what it did."""

    store: ProfileItemStore
    validator: ProfileItemValidator
    clock: Clock
    journal: list[str]
    engine: ProfileItemEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"profile item {code} not found")
        self.validator.require_valid(item)
        item.move_to(ProfileItemStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"profile item {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ProfileItemStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"profile item {code} not found")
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


def new_profile_item_service(store: ProfileItemStore, clock: Clock, flags: Registry) -> ProfileItemService:
    return ProfileItemService(
        store=store,
        validator=default_profile_item_validator(),
        clock=clock,
        journal=[],
        engine=default_profile_item_engine(flags),
    )


def profile_item_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 4782.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 4782.0:
            break
        spent += amount
        accepted += 1
    return accepted


def profile_item_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_strict_expectation_scores_for_item(items: list[StrictExpectationScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_profile_items_from_score(items: list[StrictExpectationScore]) -> list[ProfileItem]:
    out: list[ProfileItem] = []
    for item in items:
        derived = new_profile_item(item.code + "-copy", item.label())
        out.append(derived)
    return out


def balance_profile_item(item: ProfileItem) -> str:
    return classify_expectation_rollup(item.projected_total())
