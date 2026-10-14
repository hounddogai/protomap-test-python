"""Global budget proposals: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class GlobalBudgetProposalStatus(StrEnum):
    """Where a global budget proposal is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class GlobalBudgetProposal:
    """One global budget proposal, with what the planners need to act on it."""

    code: str
    title: str
    reviewer: str
    revision: int
    quantity: int
    tags: list[str]
    owner_id: str
    status: GlobalBudgetProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalBudgetProposalStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: GlobalBudgetProposalStatus) -> bool:
        match self.status:
            case GlobalBudgetProposalStatus.PROPOSED:
                match next_:
                    case GlobalBudgetProposalStatus.REJECTED:
                        return True
                return False
            case GlobalBudgetProposalStatus.APPROVED:
                return next_ == GlobalBudgetProposalStatus.WITHDRAWN
            case GlobalBudgetProposalStatus.REJECTED:
                return next_ == GlobalBudgetProposalStatus.WITHDRAWN
        return False

    def move_to(self, next_: GlobalBudgetProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global budget proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'global budget proposal'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_load(self) -> float:
        return round(float(self.revision) * float(self.quantity), 2)

    def copy(self) -> GlobalBudgetProposal:
        return GlobalBudgetProposal(
            code=self.code,
            title=self.title,
            reviewer=self.reviewer,
            revision=self.revision,
            quantity=self.quantity,
            tags=self.tags,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_global_budget_proposal(code: str, title: str) -> GlobalBudgetProposal:
    """Starts a global budget proposal in status proposed."""
    return GlobalBudgetProposal(
        code=code,
        title=title,
        reviewer="",
        revision=0,
        quantity=0,
        tags=[],
        owner_id="",
        status=GlobalBudgetProposalStatus.PROPOSED,
    )


class GlobalBudgetProposalRule(Protocol):
    """A rule a global budget proposal must pass. Check returns its problems, or none."""

    def check(self, item: GlobalBudgetProposal) -> list[str]: ...


@dataclass
class GlobalBudgetProposalQuantityRangeRule:
    min: int
    max: int

    def check(self, item: GlobalBudgetProposal) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalBudgetProposalReviewerLengthRule:
    max_length: int

    def check(self, item: GlobalBudgetProposal) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalBudgetProposalCodeLengthRule:
    max_length: int

    def check(self, item: GlobalBudgetProposal) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalBudgetProposalRequiredCodeRule:
    message: str

    def check(self, item: GlobalBudgetProposal) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalBudgetProposalRequiredReviewerRule:
    message: str

    def check(self, item: GlobalBudgetProposal) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalBudgetProposalValidator:
    """Runs every rule of a global budget proposal."""

    rules: list[GlobalBudgetProposalRule]

    def validate(self, item: GlobalBudgetProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalBudgetProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalBudgetProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_budget_proposal_validator() -> GlobalBudgetProposalValidator:
    return GlobalBudgetProposalValidator(
        rules=[GlobalBudgetProposalQuantityRangeRule(min=255, max=3600), GlobalBudgetProposalReviewerLengthRule(max_length=120), GlobalBudgetProposalCodeLengthRule(max_length=64), GlobalBudgetProposalRequiredCodeRule(message="global budget proposal needs an entry"), GlobalBudgetProposalRequiredReviewerRule(message="global budget proposal needs a value")],
    )


class GlobalBudgetProposalStore(Protocol):
    """Keeps global budget proposals by code."""

    def find(self, code: str) -> GlobalBudgetProposal | None: ...

    def save(self, item: GlobalBudgetProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalBudgetProposal]: ...


@dataclass
class MemoryGlobalBudgetProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalBudgetProposal]
    order: list[str]

    def find(self, code: str) -> GlobalBudgetProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalBudgetProposal) -> None:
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

    def list(self) -> list[GlobalBudgetProposal]:
        out: list[GlobalBudgetProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_budget_proposal_store() -> GlobalBudgetProposalStore:
    return MemoryGlobalBudgetProposalStore(items={}, order=[])


@dataclass
class CachedGlobalBudgetProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalBudgetProposalStore
    entries: dict[str, GlobalBudgetProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalBudgetProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalBudgetProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalBudgetProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalBudgetProposal]:
        return self.inner.list()


def new_cached_global_budget_proposal_store(
    inner: MemoryGlobalBudgetProposalStore,
    ttl: int,
    clock: Clock,
) -> GlobalBudgetProposalStore:
    return CachedGlobalBudgetProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalBudgetProposalQuery:
    """Selects global budget proposals. Empty fields match all."""

    title: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalBudgetProposal) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalBudgetProposal]) -> list[GlobalBudgetProposal]:
        matched: list[GlobalBudgetProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_budget_proposals(
    store: GlobalBudgetProposalStore,
    query: GlobalBudgetProposalQuery,
) -> list[GlobalBudgetProposal]:
    return query.apply(store.list())


class GlobalBudgetProposalModifier(Protocol):
    """One step of the global budget proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalBudgetProposal, value: float) -> float: ...


@dataclass
class RoundingGlobalBudgetProposalAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalBudgetProposal, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedGlobalBudgetProposalAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalBudgetProposal, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleGlobalBudgetProposalAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: GlobalBudgetProposal, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredGlobalBudgetProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalBudgetProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentGlobalBudgetProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalBudgetProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumGlobalBudgetProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalBudgetProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class GlobalBudgetProposalEngine:
    """Runs the global budget proposal steps in order and keeps a trace of each."""

    steps: list[GlobalBudgetProposalModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GlobalBudgetProposal) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalBudgetProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_global_budget_proposal_engine(flags: Registry) -> GlobalBudgetProposalEngine:
    return GlobalBudgetProposalEngine(
        steps=[RoundingGlobalBudgetProposalAdjuster(step=1.0), FlaggedGlobalBudgetProposalAdjuster(flags=flags, flag="global-budget-proposal-capped", percent=-2.8), TitleGlobalBudgetProposalAdjuster(factors={"online": 1.23}), TieredGlobalBudgetProposalAdjuster(bounds=[838.0, 3455.0, 7286.0], rates=[0.87, 1.14, 0.91]), PercentGlobalBudgetProposalAdjuster(percent=11.0), MinimumGlobalBudgetProposalAdjuster(minimum=31.6)],
        trace=[],
        floor=2.4,
        ceiling=69499.4,
    )


@dataclass
class GlobalBudgetProposalView:
    """How screens and exports show a global budget proposal."""

    code: str
    title: str
    reviewer: str
    revision: str
    quantity_text: str
    owner_id_text: str
    status_label: str


def to_global_budget_proposal_view(item: GlobalBudgetProposal) -> GlobalBudgetProposalView:
    return GlobalBudgetProposalView(
        code=item.code,
        title=truncate(item.title, 64),
        reviewer=truncate(item.reviewer, 64),
        revision=str(item.revision),
        quantity_text=str(item.quantity),
        owner_id_text=item.owner_id,
        status_label=f"{item.status}".upper(),
    )


def to_global_budget_proposal_views(items: list[GlobalBudgetProposal]) -> list[GlobalBudgetProposalView]:
    views: list[GlobalBudgetProposalView] = []
    for item in items:
        views.append(to_global_budget_proposal_view(item))
    return views


def sum_global_budget_proposal_view(view: GlobalBudgetProposalView) -> float:
    parsed_revision = int(view.revision)
    parsed_quantity = int(view.quantity_text)
    return float(parsed_revision) + float(parsed_quantity)


def global_budget_proposal_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def global_budget_proposal_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.83
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
