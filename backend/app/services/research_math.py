"""Deterministic research arithmetic; no network, expression execution or trading."""
from decimal import Decimal, localcontext
import math

from pydantic import TypeAdapter

from ..schemas.portfolio import Portfolio
from ..schemas.research_math import HoldingScenarios, ReturnPath, ResearchCalculation
from .portfolio import PortfolioService


def _d(value):
    return Decimal(str(value))


def _number(value):
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("Calculation exceeds the finite output range")
    return result


class ResearchMathService:
    def calculate(self, calculation: ResearchCalculation | dict) -> dict:
        request = TypeAdapter(ResearchCalculation).validate_python(calculation)
        with localcontext() as context:
            context.prec = 40
            if isinstance(request, HoldingScenarios):
                result = self._holdings(request)
            elif isinstance(request, ReturnPath):
                result = self._returns(request)
            else:
                result = self._models(request)
        return {"operation":request.operation,"results":result,
                "input_origin":"caller_supplied; not independently verified market data",
                "trade_executed":False,"live_quote_available":False}

    @staticmethod
    def _holdings(request):
        portfolio = Portfolio(grams=request.grams, average_cost=request.average_cost)
        def point(price):
            base = PortfolioService().analyze(portfolio, price).model_dump(mode="json")
            gross = _d(request.grams)*_d(price)
            proceeds = gross*(1-_d(request.sell_fee_rate))
            return {"price":price,"market_value":base["market_value"],"unrealized_pnl":base["pnl"],
                    "hypothetical_sell_fee":_number(gross*_d(request.sell_fee_rate)),
                    "hypothetical_net_proceeds":_number(proceeds),
                    "hypothetical_net_pnl":_number(proceeds-_d(request.grams)*_d(request.average_cost))}
        return {"currency":"CNY","price_unit":request.price_unit,"quantity_unit":"g",
                "current":point(request.current_price),"scenarios":[point(price) for price in request.scenario_prices],
                "assumptions":"No sale recorded. Hypothetical sell fee only; no spreads or other costs unless included in supplied prices."}

    @staticmethod
    def _returns(request):
        prices = [_d(price) for price in request.close_prices]
        returns = [Decimal(0),*[prices[i]/prices[i-1]-1 for i in range(1,len(prices))]]
        lagged = [0,*request.signals_after_close[:-1]]
        def compound(signals):
            equity = Decimal(1)
            for held,value in zip(signals,returns,strict=True):
                equity *= 1+held*value
            return _number(equity-1)
        return {"period_returns":[_number(value) for value in returns],"lagged_positions":lagged,
                "same_day_biased_return":compound(request.signals_after_close),
                "lagged_reference_return":compound(lagged),
                "assumptions":"Compounded, zero costs, close-to-close reference. Same-day signals are deliberately biased. No next-open quotes: neither path is a tradable execution backtest."}

    @staticmethod
    def _models(request):
        naive,price,candidate = map(_d,(request.naive_mae,request.price_mae,request.candidate_mae))
        return {"common_origins":request.common_origins,
                "failed_origins":{name:request.requested_origins-count for name,count in request.completed_origins.items()},
                "candidate_improvement_over_price_pct":_number((price-candidate)/price*100) if price else None,
                "candidate_mae_change_vs_naive_pct":_number((candidate-naive)/naive*100) if naive else None,
                "common_cohort_verified":False,
                "assumptions":"MAEs and common alignment are declared by the caller. No raw predictions were checked, no significance or model winner is established; zero-denominator ratios are unavailable."}
