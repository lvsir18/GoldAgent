"""Bounded decimal arithmetic for values supplied by users or evidence tools."""
from ..core.arithmetic import numeric_expression


class FinancialArithmeticService:
    def calculate(self, expression: str, unit: str) -> dict:
        canonical = expression.translate(str.maketrans({"×": "*", "÷": "/", "−": "-", "（": "(", "）": ")", "％": "%"}))
        value = numeric_expression(canonical)
        if value is None:
            raise ValueError("Unsupported, undefined or oversized arithmetic expression")
        return {"expression": canonical, "decimal_value": str(value), "value": float(value), "unit": unit,
            "source": "deterministic arithmetic", "scope": "arithmetic_only",
            "limitations": ["Inputs and declared units are not independently verified.",
                "No market lookup, calibrated probability, forecast or transaction is produced."]}
