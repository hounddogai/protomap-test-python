"""Global glossary term notices: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.classification.snapshot.pending_classification_group import (
    pending_classification_group_bucket,
)
from acme_data.domains.catalogops.classification.snapshot.primary_classification_threshold import (
    PrimaryClassificationThreshold,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class GlobalGlossaryTermNoticeStatus(StrEnum):
    """Where a global glossary term notice is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class GlobalGlossaryTermNotice:
    """The record of a global glossary term notice and its current status."""

    code: str
    title: str
    amount: float
    visible: bool
    margin: float
    floor_value: float
    owner_team: str
    status: GlobalGlossaryTermNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalGlossaryTermNoticeStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: GlobalGlossaryTermNoticeStatus) -> bool:
        match self.status:
            case GlobalGlossaryTermNoticeStatus.PROPOSED:
                return next_ == GlobalGlossaryTermNoticeStatus.REJECTED
            case GlobalGlossaryTermNoticeStatus.APPROVED:
                match next_:
                    case GlobalGlossaryTermNoticeStatus.REJECTED | GlobalGlossaryTermNoticeStatus.WITHDRAWN:
                        return True
                return False
            case GlobalGlossaryTermNoticeStatus.REJECTED:
                return next_ == GlobalGlossaryTermNoticeStatus.WITHDRAWN
        return False

    def move_to(self, next_: GlobalGlossaryTermNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global glossary term notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_total(self) -> float:
        return round(self.floor_value - self.amount, 2)

    def copy(self) -> GlobalGlossaryTermNotice:
        return GlobalGlossaryTermNotice(
            code=self.code,
            title=self.title,
            amount=self.amount,
            visible=self.visible,
            margin=self.margin,
            floor_value=self.floor_value,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_global_glossary_term_notice(code: str, title: str) -> GlobalGlossaryTermNotice:
    """Starts a global glossary term notice in status proposed."""
    return GlobalGlossaryTermNotice(
        code=code,
        title=title,
        amount=0.0,
        visible=False,
        margin=0.0,
        floor_value=0.0,
        owner_team="",
        status=GlobalGlossaryTermNoticeStatus.PROPOSED,
    )


class GlobalGlossaryTermNoticeRule(Protocol):
    """A rule a global glossary term notice must pass. Check returns its problems, or none."""

    def check(self, item: GlobalGlossaryTermNotice) -> list[str]: ...


@dataclass
class GlobalGlossaryTermNoticeVisibleGuardRule:
    limit: float

    def check(self, item: GlobalGlossaryTermNotice) -> list[str]:
        if item.visible and item.amount > self.limit:
            return [f"amount {item.amount} exceeds {self.limit} while visible"]
        return []


@dataclass
class GlobalGlossaryTermNoticeAmountRangeRule:
    min: float
    max: float

    def check(self, item: GlobalGlossaryTermNotice) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class GlobalGlossaryTermNoticeRequiredOwnerTeamRule:
    message: str

    def check(self, item: GlobalGlossaryTermNotice) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalGlossaryTermNoticeOwnerTeamLengthRule:
    max_length: int

    def check(self, item: GlobalGlossaryTermNotice) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalGlossaryTermNoticeMarginRangeRule:
    min: float
    max: float

    def check(self, item: GlobalGlossaryTermNotice) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class GlobalGlossaryTermNoticeValidator:
    """Runs every rule of a global glossary term notice."""

    rules: list[GlobalGlossaryTermNoticeRule]

    def validate(self, item: GlobalGlossaryTermNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalGlossaryTermNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalGlossaryTermNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_glossary_term_notice_validator() -> GlobalGlossaryTermNoticeValidator:
    return GlobalGlossaryTermNoticeValidator(
        rules=[GlobalGlossaryTermNoticeVisibleGuardRule(limit=6.5), GlobalGlossaryTermNoticeAmountRangeRule(min=3.8, max=3493.0), GlobalGlossaryTermNoticeRequiredOwnerTeamRule(message="global glossary term notice needs an entry"), GlobalGlossaryTermNoticeOwnerTeamLengthRule(max_length=120), GlobalGlossaryTermNoticeMarginRangeRule(min=6.8, max=1383.3)],
    )


class GlobalGlossaryTermNoticeStore(Protocol):
    """Keeps global glossary term notices by code."""

    def find(self, code: str) -> GlobalGlossaryTermNotice | None: ...

    def save(self, item: GlobalGlossaryTermNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalGlossaryTermNotice]: ...


@dataclass
class MemoryGlobalGlossaryTermNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalGlossaryTermNotice]
    order: list[str]

    def find(self, code: str) -> GlobalGlossaryTermNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalGlossaryTermNotice) -> None:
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

    def list(self) -> list[GlobalGlossaryTermNotice]:
        out: list[GlobalGlossaryTermNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_glossary_term_notice_store() -> GlobalGlossaryTermNoticeStore:
    return MemoryGlobalGlossaryTermNoticeStore(items={}, order=[])


@dataclass
class CachedGlobalGlossaryTermNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalGlossaryTermNoticeStore
    entries: dict[str, GlobalGlossaryTermNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalGlossaryTermNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalGlossaryTermNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalGlossaryTermNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalGlossaryTermNotice]:
        return self.inner.list()


def new_cached_global_glossary_term_notice_store(
    inner: MemoryGlobalGlossaryTermNoticeStore,
    ttl: int,
    clock: Clock,
) -> GlobalGlossaryTermNoticeStore:
    return CachedGlobalGlossaryTermNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalGlossaryTermNoticeQuery:
    """Selects global glossary term notices. Empty fields match all."""

    owner_team: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalGlossaryTermNotice) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalGlossaryTermNotice]) -> list[GlobalGlossaryTermNotice]:
        matched: list[GlobalGlossaryTermNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_glossary_term_notices(
    store: GlobalGlossaryTermNoticeStore,
    query: GlobalGlossaryTermNoticeQuery,
) -> list[GlobalGlossaryTermNotice]:
    return query.apply(store.list())


class GlobalGlossaryTermNoticeStep(Protocol):
    """One step of the global glossary term notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalGlossaryTermNotice, value: float) -> float: ...


@dataclass
class RoundingGlobalGlossaryTermNoticeAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalGlossaryTermNotice, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedGlobalGlossaryTermNoticeAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalGlossaryTermNotice, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredGlobalGlossaryTermNoticeAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalGlossaryTermNotice, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class GlobalGlossaryTermNoticeMarginOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus margin times {self.weight}"

    def adjust(self, item: GlobalGlossaryTermNotice, value: float) -> float:
        return value + item.margin * self.weight


@dataclass
class OwnerTeamGlobalGlossaryTermNoticeAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: GlobalGlossaryTermNotice, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumGlobalGlossaryTermNoticeAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalGlossaryTermNotice, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class GlobalGlossaryTermNoticeEngine:
    """Runs the global glossary term notice steps in order and keeps a trace of each."""

    steps: list[GlobalGlossaryTermNoticeStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: GlobalGlossaryTermNotice) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[GlobalGlossaryTermNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_global_glossary_term_notice_engine(flags: Registry) -> GlobalGlossaryTermNoticeEngine:
    return GlobalGlossaryTermNoticeEngine(
        steps=[RoundingGlobalGlossaryTermNoticeAdjuster(step=0.1), FlaggedGlobalGlossaryTermNoticeAdjuster(flags=flags, flag="global-glossary-term-notice-batched", percent=0.6), TieredGlobalGlossaryTermNoticeAdjuster(bounds=[1712.0, 2161.0, 4642.0, 9247.0], rates=[1.07, 0.85, 1.03, 1.06]), GlobalGlossaryTermNoticeMarginOffsetAdjuster(weight=0.62), OwnerTeamGlobalGlossaryTermNoticeAdjuster(factors={"north": 1.01}), MinimumGlobalGlossaryTermNoticeAdjuster(minimum=3.4)],
        trace=[],
        floor=3.9,
        ceiling=69724.3,
    )


@dataclass
class GlobalGlossaryTermNoticeView:
    """How screens and exports show a global glossary term notice."""

    code: str
    title: str
    amount: str
    visible: str
    margin_text: str
    floor_value: str
    owner_team: str
    status_label: str


def to_global_glossary_term_notice_view(item: GlobalGlossaryTermNotice) -> GlobalGlossaryTermNoticeView:
    return GlobalGlossaryTermNoticeView(
        code=item.code,
        title=item.title,
        amount=format(item.amount, ".2f"),
        visible=f"{item.visible}",
        margin_text=format(item.margin, ".2f"),
        floor_value=format(item.floor_value, ".2f"),
        owner_team=item.owner_team,
        status_label=f"{item.status}".upper(),
    )


def to_global_glossary_term_notice_views(
    items: list[GlobalGlossaryTermNotice],
) -> list[GlobalGlossaryTermNoticeView]:
    views: list[GlobalGlossaryTermNoticeView] = []
    for item in items:
        views.append(to_global_glossary_term_notice_view(item))
    return views


def sum_global_glossary_term_notice_view(view: GlobalGlossaryTermNoticeView) -> float:
    parsed_amount = float(view.amount)
    parsed_margin = float(view.margin_text)
    parsed_floor_value = float(view.floor_value)
    return parsed_amount + parsed_margin + parsed_floor_value


@dataclass
class GlobalGlossaryTermNoticeWorkflow:
    """Moves global glossary term notices through their life cycle and keeps a journal of what it did."""

    store: GlobalGlossaryTermNoticeStore
    validator: GlobalGlossaryTermNoticeValidator
    clock: Clock
    journal: list[str]
    engine: GlobalGlossaryTermNoticeEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global glossary term notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalGlossaryTermNoticeStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global glossary term notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalGlossaryTermNoticeStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global glossary term notice {code} not found")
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


def new_global_glossary_term_notice_workflow(
    store: GlobalGlossaryTermNoticeStore,
    clock: Clock,
    flags: Registry,
) -> GlobalGlossaryTermNoticeWorkflow:
    return GlobalGlossaryTermNoticeWorkflow(
        store=store,
        validator=default_global_glossary_term_notice_validator(),
        clock=clock,
        journal=[],
        engine=default_global_glossary_term_notice_engine(flags),
    )


def normalize_global_glossary_term_notice_code(code: str) -> str:
    """Puts a global glossary term notice code in its canonical GGTN- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GGTN-"):
        return clean
    return f"GGTN-{clean.replace(' ', '-')}"


def global_glossary_term_notice_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def global_glossary_term_notice_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def summarize_primary_classification_thresholds_for_notice(
    items: list[PrimaryClassificationThreshold],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_global_glossary_term_notices_from_threshold(
    items: list[PrimaryClassificationThreshold],
) -> list[GlobalGlossaryTermNotice]:
    out: list[GlobalGlossaryTermNotice] = []
    for item in items:
        derived = new_global_glossary_term_notice(item.code + "-copy", item.label())
        out.append(derived)
    return out


def settle_global_glossary_term_notice(item: GlobalGlossaryTermNotice) -> str:
    return pending_classification_group_bucket(item.projected_total())
