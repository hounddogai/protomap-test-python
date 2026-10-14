"""Rule set templates: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.incident.rollup.incident_budget import IncidentBudget
from acme_data.domains.quality.incident.rollup.incident_rollup import incident_rollup_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class RuleSetTemplateStatus(StrEnum):
    """Where a rule set template is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RuleSetTemplate:
    """A rule set template. Its code is unique within a tenant."""

    code: str
    name: str
    phone: str
    discount: float
    dataset_id: str
    ends_at: int
    status: RuleSetTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RuleSetTemplateStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RuleSetTemplateStatus) -> bool:
        match self.status:
            case RuleSetTemplateStatus.PROPOSED:
                match next_:
                    case RuleSetTemplateStatus.REJECTED | RuleSetTemplateStatus.WITHDRAWN:
                        return True
                return False
            case RuleSetTemplateStatus.APPROVED:
                return next_ == RuleSetTemplateStatus.REJECTED or next_ == RuleSetTemplateStatus.WITHDRAWN
            case RuleSetTemplateStatus.REJECTED:
                match next_:
                    case RuleSetTemplateStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: RuleSetTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rule set template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'rule set template'} {self.code}"

    def effective_value(self) -> float:
        return round(self.discount - float(self.ends_at), 2)

    def copy(self) -> RuleSetTemplate:
        return RuleSetTemplate(
            code=self.code,
            name=self.name,
            phone=self.phone,
            discount=self.discount,
            dataset_id=self.dataset_id,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_rule_set_template(code: str, name: str) -> RuleSetTemplate:
    """Starts a rule set template in status proposed."""
    return RuleSetTemplate(
        code=code,
        name=name,
        phone="",
        discount=0.0,
        dataset_id="",
        ends_at=0,
        status=RuleSetTemplateStatus.PROPOSED,
    )


class RuleSetTemplateRule(Protocol):
    """A rule a rule set template must pass. Check returns its problems, or none."""

    def check(self, item: RuleSetTemplate) -> list[str]: ...


@dataclass
class RuleSetTemplatePhoneLengthRule:
    max_length: int

    def check(self, item: RuleSetTemplate) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RuleSetTemplateEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: RuleSetTemplate) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class RuleSetTemplateCodeLengthRule:
    max_length: int

    def check(self, item: RuleSetTemplate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RuleSetTemplateRequiredPhoneRule:
    message: str

    def check(self, item: RuleSetTemplate) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class RuleSetTemplateValidator:
    """Runs every rule of a rule set template."""

    rules: list[RuleSetTemplateRule]

    def validate(self, item: RuleSetTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RuleSetTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RuleSetTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rule_set_template_validator() -> RuleSetTemplateValidator:
    return RuleSetTemplateValidator(
        rules=[RuleSetTemplatePhoneLengthRule(max_length=255), RuleSetTemplateEndsAtRangeRule(min=255, max=3600), RuleSetTemplateCodeLengthRule(max_length=3600), RuleSetTemplateRequiredPhoneRule(message="rule set template needs a value")],
    )


class RuleSetTemplateStore(Protocol):
    """Keeps rule set templates by code."""

    def find(self, code: str) -> RuleSetTemplate | None: ...

    def save(self, item: RuleSetTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RuleSetTemplate]: ...


@dataclass
class MemoryRuleSetTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RuleSetTemplate]
    order: list[str]

    def find(self, code: str) -> RuleSetTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RuleSetTemplate) -> None:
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

    def list(self) -> list[RuleSetTemplate]:
        out: list[RuleSetTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rule_set_template_store() -> RuleSetTemplateStore:
    return MemoryRuleSetTemplateStore(items={}, order=[])


@dataclass
class CachedRuleSetTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRuleSetTemplateStore
    entries: dict[str, RuleSetTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RuleSetTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RuleSetTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RuleSetTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RuleSetTemplate]:
        return self.inner.list()


def new_cached_rule_set_template_store(
    inner: MemoryRuleSetTemplateStore,
    ttl: int,
    clock: Clock,
) -> RuleSetTemplateStore:
    return CachedRuleSetTemplateStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RuleSetTemplateQuery:
    """Selects rule set templates. Empty fields match all."""

    name: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: RuleSetTemplate) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RuleSetTemplate]) -> list[RuleSetTemplate]:
        matched: list[RuleSetTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rule_set_templates(store: RuleSetTemplateStore, query: RuleSetTemplateQuery) -> list[RuleSetTemplate]:
    return query.apply(store.list())


class RuleSetTemplateModifier(Protocol):
    """One step of the rule set template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RuleSetTemplate, value: float) -> float: ...


@dataclass
class MinimumRuleSetTemplateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RuleSetTemplate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapRuleSetTemplateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RuleSetTemplate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentRuleSetTemplateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RuleSetTemplate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRuleSetTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RuleSetTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class NameRuleSetTemplateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: RuleSetTemplate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RuleSetTemplateEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: RuleSetTemplate, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class RuleSetTemplateEngine:
    """Runs the rule set template steps in order and keeps a trace of each."""

    steps: list[RuleSetTemplateModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RuleSetTemplate) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[RuleSetTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_rule_set_template_engine() -> RuleSetTemplateEngine:
    return RuleSetTemplateEngine(
        steps=[MinimumRuleSetTemplateAdjuster(minimum=5.6), CapRuleSetTemplateAdjuster(cap=7613.0), PercentRuleSetTemplateAdjuster(percent=-20.9), RoundingRuleSetTemplateAdjuster(step=0.1), NameRuleSetTemplateAdjuster(factors={"east": 0.75, "retail": 0.93, "south": 1.14}), RuleSetTemplateEndsAtOffsetAdjuster(weight=1.91)],
        trace=[],
        floor=3.2,
        ceiling=9542.6,
    )


@dataclass
class RuleSetTemplateView:
    """How screens and exports show a rule set template."""

    code: str
    name: str
    phone_text: str
    discount: str
    dataset_id: str
    ends_at_text: str
    status_label: str


def to_rule_set_template_view(item: RuleSetTemplate) -> RuleSetTemplateView:
    return RuleSetTemplateView(
        code=truncate(item.code, 40),
        name=item.name,
        phone_text=item.phone,
        discount=format(item.discount, ".2f"),
        dataset_id=truncate(item.dataset_id, 80),
        ends_at_text=str(item.ends_at),
        status_label=f"{item.status}".upper(),
    )


def to_rule_set_template_views(items: list[RuleSetTemplate]) -> list[RuleSetTemplateView]:
    views: list[RuleSetTemplateView] = []
    for item in items:
        views.append(to_rule_set_template_view(item))
    return views


def sum_rule_set_template_view(view: RuleSetTemplateView) -> float:
    parsed_discount = float(view.discount)
    parsed_ends_at = int(view.ends_at_text)
    return parsed_discount + float(parsed_ends_at)


@dataclass
class RuleSetTemplateService:
    """Moves rule set templates through their life cycle and keeps a journal of what it did."""

    store: RuleSetTemplateStore
    validator: RuleSetTemplateValidator
    clock: Clock
    journal: list[str]
    engine: RuleSetTemplateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rule set template {code} not found")
        self.validator.require_valid(item)
        item.move_to(RuleSetTemplateStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rule set template {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RuleSetTemplateStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rule set template {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_rule_set_template_service(store: RuleSetTemplateStore, clock: Clock) -> RuleSetTemplateService:
    return RuleSetTemplateService(
        store=store,
        validator=default_rule_set_template_validator(),
        clock=clock,
        journal=[],
        engine=default_rule_set_template_engine(),
    )


def merge_rule_set_template_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_rule_set_template_code(code: str) -> str:
    """Puts a rule set template code in its canonical RST- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RST-"):
        return clean
    return f"RST-{clean.replace(' ', '-')}"


def classify_rule_set_template(score: float) -> str:
    """Names the band a rule set template score falls in."""
    if score < 21.9:
        return "critical"
    if score < 37.5:
        return "high"
    if score < 80.7:
        return "minimal"
    if score < 92.1:
        return "watch"
    return "low"


def rule_set_template_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.27
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_incident_budgets_for_template(items: list[IncidentBudget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_rule_set_templates_from_budget(items: list[IncidentBudget]) -> list[RuleSetTemplate]:
    out: list[RuleSetTemplate] = []
    for item in items:
        derived = new_rule_set_template(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def assign_rule_set_template(item: RuleSetTemplate) -> float:
    return incident_rollup_weight(5, True)
