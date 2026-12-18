"""Three-valued evaluation for declarative business rules."""

import operator
from typing import Literal

from schemas.common import Condition, ConditionGroup, KnowledgeReference, Unknown, Value
from schemas.ontology_ir import BusinessRule

Truth = Literal["true", "false", "unknown"]
COMPARISONS = {
    "EQ": operator.eq, "NE": operator.ne, "GT": operator.gt,
    "GE": operator.ge, "LT": operator.lt, "LE": operator.le,
    "=": operator.eq, "!=": operator.ne, ">": operator.gt,
    ">=": operator.ge, "<": operator.lt, "<=": operator.le,
}


def _logical(op, values) -> Truth:
    if op == "NOT":
        return {"true": "false", "false": "true", "unknown": "unknown"}[values[0]]
    if op == "AND":
        return "false" if "false" in values else "unknown" if "unknown" in values else "true"
    return "true" if "true" in values else "unknown" if "unknown" in values else "false"


def evaluate_condition(condition, facts: dict) -> Truth:
    if condition == "TRUE":
        return "true"
    if isinstance(condition, ConditionGroup):
        return _logical(condition.operator, [evaluate_condition(item, facts) for item in condition.conditions])
    if not isinstance(condition, Condition):
        return "unknown"
    left = facts.get(condition.object.root, {}).get(condition.property)
    right = condition.value
    if left is None or isinstance(left, Unknown):
        return "unknown"
    op = condition.operator.upper()
    if op == "EXISTS":
        return "true"
    if isinstance(left, Value):
        if isinstance(right, Value) and left.unit != right.unit:
            return "unknown"
        left = left.value
    elif isinstance(right, Value) and right.unit is not None:
        return "unknown"
    if isinstance(right, Value):
        right = right.value
    elif isinstance(right, KnowledgeReference):
        right = right.root
    if right is None or isinstance(right, Unknown) or isinstance(left, Unknown):
        return "unknown"
    comparison = COMPARISONS.get(op)
    try:
        if op == "IN" and isinstance(right, list):
            result = left in right
        elif comparison is not None:
            numeric = isinstance(left, (int, float)) and not isinstance(left, bool)
            numeric_right = isinstance(right, (int, float)) and not isinstance(right, bool)
            if not (numeric and numeric_right) and type(left) is not type(right):
                return "unknown"
            result = comparison(left, right)
        else:
            return "unknown"
    except (TypeError, ValueError):
        return "unknown"
    return "true" if result else "false"


def evaluate_rule(rule: BusinessRule, facts: dict, *, scope: str | None = None) -> Truth:
    if rule.review_status != "confirmed":
        return "unknown"
    if scope is None:
        return "unknown"
    if scope != rule.scope:
        return "false"
    condition = evaluate_condition(rule.condition, facts)
    exceptions = _logical("OR", [evaluate_condition(item, facts) for item in rule.exceptions])
    return _logical("AND", [condition, _logical("NOT", [exceptions])])
