"""Bounded decimal arithmetic for values supplied by users or evidence tools."""
import ast

from ..core.arithmetic import numeric_expression


class FinancialArithmeticService:
    def calculate(self, expression: str, unit: str) -> dict:
        canonical = expression.translate(str.maketrans({"×": "*", "÷": "/", "−": "-", "（": "(", "）": ")", "％": "%"}))
        value = numeric_expression(canonical)
        if value is None:
            raise ValueError("Unsupported, undefined or oversized arithmetic expression")
        return {"expression": canonical, "decimal_value": str(value), "value": float(value), "unit": unit,
            "verified_steps": self._steps(canonical, value),
            "source": "deterministic arithmetic", "scope": "arithmetic_only",
            "limitations": ["Inputs and declared units are not independently verified.",
                "No market lookup, calibrated probability, forecast or transaction is produced."]}

    @staticmethod
    def _steps(expression, value):
        """At most eight exact arithmetic equalities; intermediate units are unknown."""
        final={"expression":expression,"decimal_value":str(value)}
        # Percentage literals have already been verified by numeric_expression;
        # they are not Python AST syntax, so retain just their verified full result.
        if '%' in expression:
            return [final]
        tree=ast.parse(expression.strip(),mode='eval')
        steps=[]
        for node in ast.walk(tree):
            if node is tree.body or not isinstance(node,ast.BinOp):
                continue
            fragment=ast.get_source_segment(expression.strip(),node)
            result=numeric_expression(fragment)
            if result is not None:
                steps.append({'expression':fragment,'decimal_value':str(result)})
        return [*steps[:7],final]
