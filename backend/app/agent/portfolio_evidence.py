"""Evidence requirements for explicit current-price valuations of saved holdings."""

import math
import re


SAVED_HOLDINGS = re.compile(
    r"(?:已保存|已录入|我当前的|我的).{0,8}(?:持仓|仓位)|\b(?:my|our) (?:saved|current) (?:holdings|position|portfolio)\b",
    re.I,
)
CURRENT_QUOTE = re.compile(r"(?:当前|实时|最新|现在的)(?:黄金|金|市场|参考|交易){0,2}价|现价|\b(?:current|latest|live) (?:gold |reference |market )?price\b", re.I)
PNL_REQUEST = re.compile(r"(?:计算|测算|算一下|算下).{0,12}(?:盈亏|浮盈|浮亏)|(?:盈亏|浮盈|浮亏).{0,6}是多少|\b(?:calculate|compute)\b.{0,24}\b(?:p[&/]?nl|profit|loss)\b", re.I)
SUPPLIED_PRICE = re.compile(r"(?:假设|如果|情景|分别|不查价|不查询行情|\bwhat if\b|\bhypothetical\b)|\d[\d,.]*\s*(?:元|CNY|RMB|USD)\s*(?:[/／每]\s*)?(?:克|g|oz)|(?:价格|现价|参考价|金价|price)\s*(?:为|是|[:：=]|is\b|of\b)\s*\d", re.I)


def _finite(value: object) -> bool:
    return type(value) in (int, float) and math.isfinite(value)


def requires_saved_portfolio_valuation(question: str, holdings: dict) -> bool:
    grams, cost = holdings.get("grams"), holdings.get("average_cost")
    return bool(
        _finite(grams) and grams > 0 and _finite(cost) and cost >= 0
        and SAVED_HOLDINGS.search(question) and CURRENT_QUOTE.search(question)
        and PNL_REQUEST.search(question) and not SUPPLIED_PRICE.search(question)
    )


def missing_portfolio_evidence(results: list[dict]) -> str | None:
    """Require a successful quote and a calculation using it in a later model round."""
    quote_rounds = {}
    for result in results:
        output = result.get("output")
        batch = result.get("model_step")
        if result.get("error") or not isinstance(output, dict) or not isinstance(batch, int):
            continue
        if result["tool"] == "get_gold_spot_price":
            price = output.get("price")
            metadata = output.get("metadata")
            if _finite(price) and price > 0 and isinstance(metadata, dict) and metadata.get("currency") == "CNY/g":
                quote_rounds.setdefault(price, batch)
        elif result["tool"] == "analyze_portfolio" and output.get("pnl_type") == "unrealized" and _finite(output.get("pnl")):
            price = output.get("current_price")
            if _finite(price) and price in quote_rounds and quote_rounds[price] < batch:
                return None
    return "calculation" if quote_rounds else "quote"


PORTFOLIO_FOLLOWUP = {
    "quote": "本轮请求按当前参考价计算持仓盈亏，但尚无成功取得的人民币/克参考价。先通过原生调用 get_gold_spot_price 取得报价，后续才核算持仓。不要猜测价格或现在宣布采集完成。",
    "calculation": "参考价已取得，持仓盈亏尚未完成工具核算。本轮通过原生调用 analyze_portfolio，将本轮已取得的人民币/克参考价原样填入 current_price，并使用当前有效的克数 grams 和均价 average_cost。遵守当轮输入优先级，不使用旧持仓，不自行计算，不重复查询已有报价。只有实际请求这项核算后才能同时要求完成采集。",
}
