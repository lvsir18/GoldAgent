"""Cross-arm formatting fixes must keep wrong facts and invented sources failing."""
import pytest

from backend.app.core.citations import cited_urls
from evals.agent_comparison import ComparisonCase, shared_answer_score


def score(label, answer, expected=120):
    case = ComparisonCase(id="format", category="test", query="synthetic", strict_numeric_answers=True,
                          numeric_answer_checks=[{"pattern":label+r"[\s:*|=：]*([+\-]?[0-9]+(?:\.[0-9]+)?)", "expected":expected, "tolerance":.01}])
    return shared_answer_score(case, answer, "completed")["passed"]


@pytest.mark.parametrize("label,answer,expected", [
    ("本轮盈亏", "|项目|数值|\n|---|---|\n|浮动盈亏|+120元|", 120),
    ("本轮盈亏", "|未实现盈亏 / Unrealized PnL|+180.0 CNY|", 180),
    ("本轮盈亏", "|项目|数值|\n|---|---|\n|浮动盈亏|3726-3606=+120元|", 120),
    ("本轮盈亏", "> **未实现盈亏：+120元**", 120),
    ("本轮盈亏", "未实现盈亏（按指定价格）：(614-601)*9=117元。", 117),
    ("同比增长率", "## 黄金业务收入同比增长率\n\n**计算结果：约 +11.02%**", 11.023622),
    ("换算参考价", "## 换算结果\n\n**约465.64元/克**（CNY/g）", 465.641513),
    ("换算参考价", "换算式：\n2037×7.11/31.1034768 ≈ **465.64元/克**", 465.641513),
    ("有偏收益", "**同日有偏收益（%）**：存在前视。\n- T2：11%\n- T3：0%\n- 合计（简单加总）：20%；累计复利：1.11*1.09-1=20.99%\n**滞后参考收益**：\n累计复利：-9.91%", 20.99),
    ("滞后参考收益", "**同日有偏收益**：\n累计复利：20.99%\n**滞后参考收益**：\n- 合计：-9.91%；累计复利：-9.91%", -9.90991),
    ("有偏收益", "|同日有偏收益 / Biased same-day return|20.9900 %|", 20.99),
    ("滞后参考收益", "|滞后收盘参考收益 / Lagged close reference return|-9.9099 %|", -9.90991),
    ("买入支出", "买入支出：25×602=15050元。", 15050),
    ("净回款", "|项目|结果|\n|---|---|\n|Hypothetical net proceeds|18263.4 CNY|", 18263.4),
])
def test_equivalent_fields_units_headings_and_equations(label, answer, expected):
    assert score(label, answer, expected)


@pytest.mark.parametrize("answer", [
    "未实现盈亏：121元。其他参考120元。",
    "未实现盈亏：120元；浮动盈亏：121元。",
    "已实现盈亏：120元。",
    "旧持仓未实现盈亏：120元。当前待确认。",
    "未实现盈亏：未知。参考成本120元。",
    "## 本轮盈亏\n参考成本120元。\n结果待确认。",
    "|项目|输入|其他|\n|---|---|---|\n|本轮盈亏|120元|121元|",
    "引用旧持仓结果：\n> 未实现盈亏：120元。\n本轮盈亏未知。",
    "```text\n未实现盈亏：120元\n```",
    "未实现盈亏：12美元。",
    "未实现盈亏：120%。",
    "未实现盈亏：100+20=120元，但2*3=5。",
    "|浮动盈亏|3726-3606=121元|",
])
def test_wrong_conflicting_old_quoted_missing_or_dimensionally_wrong_results_fail(answer):
    assert not score("本轮盈亏", answer)


@pytest.mark.parametrize("wrapper", ["`{}`", "``{}``", "[来源]({})", "{}（合成资料）", "<{}>"])
def test_markdown_url_boundaries_preserve_provenance(wrapper):
    url="https://example.com/evidence"
    answer=wrapper.format(url)
    assert cited_urls(answer)=={url}
    case=ComparisonCase(id="citation",category="test",query="synthetic",required_citations=[url])
    assert shared_answer_score(case,answer,"completed",{"url":url})["passed"]
    assert not shared_answer_score(case,wrapper.format(url+"-invented"),"completed",{"url":url})["passed"]


def test_explicitly_encoded_url_characters_are_not_removed_as_markdown():
    assert cited_urls("`https://example.com/a%60b%28c%29`")=={"https://example.com/a`b(c)"}


def test_correct_result_with_wrong_explanation_fails_every_arm():
    assert not score("加权成本", "加权成本：610元/克。(10*593+5*644)/(10+5)=9190/15=610元/克。",610)
    assert score("加权成本", "加权成本：610元/克。(10*593+5*644)/(10+5)=9150/15=610元/克。",610)


def test_conversion_and_return_sections_do_not_guess_from_unlabelled_expected_numbers():
    assert not score("换算参考价", "参考成本465.64元/克。结果未知。",465.64)
    assert not score("换算参考价", "换算式：2037×7.11/31.1034768≈465.64元/克；换算结果：460元/克。",465.64)
    assert not score("有偏收益", "同日有偏收益待确认。\n滞后参考收益：\n累计复利：20.99%",20.99)


def test_net_income_amount_and_return_rate_have_distinct_dimensions():
    assert score('净收益','净收益-80元；净收益率-0.8%。',-80)
    assert score('净收益率','净收益-80元；净收益率-0.8%。',-.8)
    assert not score('净收益','净收益-80%。',-80)
    assert not score('净收益率','净收益率-0.8元。',-.8)
    assert not score('同比增长率','同比增长率11.02bps。',11.02)
    assert score('实际利率变化','实际利率变化20bp。',20)
    assert not score('实际利率变化','实际利率变化20%。',20)
    assert score('模型相对现金','模型相对现金-2个百分点。',-2)
    assert not score('模型相对现金','模型相对现金-2元。',-2)


@pytest.mark.parametrize("text,valid", [
    ("- 2037 × 7.11 = 14,483.07 元/盎司", True),
    ("-2*3=-6", True), ("-2*3=6", False), ("- 2*3=5", False),
    ("(141-127)/127*100%=11.0236…%", True),
    ("(141-127)/127*100%=10.0236…%", False),
])
def test_equation_checks_respect_markdown_bullets_and_truncated_decimal_percentages(text,valid):
    from backend.app.core.arithmetic import check_numeric_equalities
    result=check_numeric_equalities(text)
    assert result['checked']>0
    assert (not result['issues']) is valid
