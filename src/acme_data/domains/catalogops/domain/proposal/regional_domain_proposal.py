"""Regional domain proposals: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class RegionalDomainProposalStatus(StrEnum):
    """Where a regional domain proposal is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RegionalDomainProposal:
    """A regional domain proposal. Its code is unique within a tenant."""

    code: str
    label: str
    budget: float
    currency: str
    tags: list[str]
    priority: int
    status: RegionalDomainProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalDomainProposalStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RegionalDomainProposalStatus) -> bool:
        match self.status:
            case RegionalDomainProposalStatus.PLANNED:
                match next_:
                    case RegionalDomainProposalStatus.SCHEDULED:
                        return True
                return False
            case RegionalDomainProposalStatus.SCHEDULED:
                match next_:
                    case RegionalDomainProposalStatus.COMPLETED:
                        return True
                return False
            case RegionalDomainProposalStatus.IN_PROGRESS:
                return next_ == RegionalDomainProposalStatus.CANCELLED
            case RegionalDomainProposalStatus.COMPLETED:
                match next_:
                    case RegionalDomainProposalStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalDomainProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional domain proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_total(self) -> float:
        return round(float(self.priority) * self.budget, 2)

    def copy(self) -> RegionalDomainProposal:
        return RegionalDomainProposal(
            code=self.code,
            label=self.label,
            budget=self.budget,
            currency=self.currency,
            tags=self.tags,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_regional_domain_proposal(code: str, label: str) -> RegionalDomainProposal:
    """Starts a regional domain proposal in status planned."""
    return RegionalDomainProposal(
        code=code,
        label=label,
        budget=0.0,
        currency="",
        tags=[],
        priority=0,
        status=RegionalDomainProposalStatus.PLANNED,
    )


class RegionalDomainProposalRule(Protocol):
    """A rule a regional domain proposal must pass. Check returns its problems, or none."""

    def check(self, item: RegionalDomainProposal) -> list[str]: ...


@dataclass
class RegionalDomainProposalRequiredLabelRule:
    message: str

    def check(self, item: RegionalDomainProposal) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalDomainProposalBudgetRangeRule:
    min: float
    max: float

    def check(self, item: RegionalDomainProposal) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class RegionalDomainProposalCodePrefixRule:
    prefix: str

    def check(self, item: RegionalDomainProposal) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalDomainProposalCodeLengthRule:
    max_length: int

    def check(self, item: RegionalDomainProposal) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalDomainProposalRequiredCurrencyRule:
    message: str

    def check(self, item: RegionalDomainProposal) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalDomainProposalValidator:
    """Runs every rule of a regional domain proposal."""

    rules: list[RegionalDomainProposalRule]

    def validate(self, item: RegionalDomainProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalDomainProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalDomainProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_domain_proposal_validator() -> RegionalDomainProposalValidator:
    return RegionalDomainProposalValidator(
        rules=[RegionalDomainProposalRequiredLabelRule(message="regional domain proposal needs an entry"), RegionalDomainProposalBudgetRangeRule(min=5.1, max=1046.7), RegionalDomainProposalCodePrefixRule(prefix="X"), RegionalDomainProposalCodeLengthRule(max_length=120), RegionalDomainProposalRequiredCurrencyRule(message="regional domain proposal needs this field")],
    )


class RegionalDomainProposalStore(Protocol):
    """Keeps regional domain proposals by code."""

    def find(self, code: str) -> RegionalDomainProposal | None: ...

    def save(self, item: RegionalDomainProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalDomainProposal]: ...


@dataclass
class MemoryRegionalDomainProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalDomainProposal]
    order: list[str]

    def find(self, code: str) -> RegionalDomainProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalDomainProposal) -> None:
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

    def list(self) -> list[RegionalDomainProposal]:
        out: list[RegionalDomainProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_domain_proposal_store() -> RegionalDomainProposalStore:
    return MemoryRegionalDomainProposalStore(items={}, order=[])


@dataclass
class CachedRegionalDomainProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalDomainProposalStore
    entries: dict[str, RegionalDomainProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalDomainProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalDomainProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalDomainProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalDomainProposal]:
        return self.inner.list()


def new_cached_regional_domain_proposal_store(
    inner: MemoryRegionalDomainProposalStore,
    ttl: int,
    clock: Clock,
) -> RegionalDomainProposalStore:
    return CachedRegionalDomainProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalDomainProposalQuery:
    """Selects regional domain proposals. Empty fields match all."""

    label: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalDomainProposal) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalDomainProposal]) -> list[RegionalDomainProposal]:
        matched: list[RegionalDomainProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_domain_proposals(
    store: RegionalDomainProposalStore,
    query: RegionalDomainProposalQuery,
) -> list[RegionalDomainProposal]:
    return query.apply(store.list())


class RegionalDomainProposalAdjuster(Protocol):
    """One step of the regional domain proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalDomainProposal, value: float) -> float: ...


@dataclass
class RoundingRegionalDomainProposalAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalDomainProposal, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedRegionalDomainProposalAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalDomainProposal, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelRegionalDomainProposalAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: RegionalDomainProposal, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapRegionalDomainProposalAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalDomainProposal, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumRegionalDomainProposalAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalDomainProposal, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentRegionalDomainProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalDomainProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalDomainProposalEngine:
    """Runs the regional domain proposal steps in order and keeps a trace of each."""

    steps: list[RegionalDomainProposalAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RegionalDomainProposal) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalDomainProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_regional_domain_proposal_engine(flags: Registry) -> RegionalDomainProposalEngine:
    return RegionalDomainProposalEngine(
        steps=[RoundingRegionalDomainProposalAdjuster(step=0.05), FlaggedRegionalDomainProposalAdjuster(flags=flags, flag="regional-domain-proposal-rolling", percent=5.8), LabelRegionalDomainProposalAdjuster(factors={"retail": 1.06, "north": 0.79, "west": 0.98}), CapRegionalDomainProposalAdjuster(cap=46423.0), MinimumRegionalDomainProposalAdjuster(minimum=30.6), PercentRegionalDomainProposalAdjuster(percent=2.4)],
        trace=[],
        floor=2.9,
        ceiling=58545.9,
    )


@dataclass
class RegionalDomainProposalView:
    """How screens and exports show a regional domain proposal."""

    code: str
    label: str
    budget_text: str
    currency_text: str
    priority_text: str
    status_label: str


def to_regional_domain_proposal_view(item: RegionalDomainProposal) -> RegionalDomainProposalView:
    return RegionalDomainProposalView(
        code=item.code,
        label=truncate(item.label, 80),
        budget_text=format(item.budget, ".2f"),
        currency_text=item.currency,
        priority_text=str(item.priority),
        status_label=f"{item.status}".upper(),
    )


def to_regional_domain_proposal_views(items: list[RegionalDomainProposal]) -> list[RegionalDomainProposalView]:
    views: list[RegionalDomainProposalView] = []
    for item in items:
        views.append(to_regional_domain_proposal_view(item))
    return views


def sum_regional_domain_proposal_view(view: RegionalDomainProposalView) -> float:
    parsed_budget = float(view.budget_text)
    parsed_priority = int(view.priority_text)
    return parsed_budget + float(parsed_priority)


def regional_domain_proposal_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.38
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_regional_domain_proposal_code(code: str) -> str:
    """Puts a regional domain proposal code in its canonical RDP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RDP-"):
        return clean
    return f"RDP-{clean.replace(' ', '-')}"


def merge_regional_domain_proposal_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def regional_domain_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 20767.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 20767.0:
            break
        spent += amount
        accepted += 1
    return accepted
