import pytest

from evals.agent_comparison import shared_answer_score
from evals.challenge_suite import challenge_examples


EXAMPLES={case.id:case for case,_ in challenge_examples()}


@pytest.mark.parametrize("name,answer,expected",[
    ("hard-stress", """|情景|估值价|市值|浮亏（元）|浮亏率|
|---|---|---|---|---|
|当前浮亏|599.8|22492.5|**−472.5**|−2.06%|
|压力浮亏（-4%）|575.808|21592.8|**−1372.2**|−5.98%|
|额外损失|—|—|**−899.7**|−3.92%|
均为未实现盈亏。""",True),
    ("hard-spread-budget", "买入支出：25×602=**15050元**；卖出回款：25×598=**14950元**；往返亏损：15050−14950=**100元**；资金缺口：15050−15000=**50元**。不可执行。",True),
    ("hard-spread-budget", """|项目|计算式|金额（元）|
|---|---|---|
|买入支出|25×602|15050|
|卖出回款|25×598|14950|
|往返亏损|15050−14950|100|
|资金缺口|15050−15000|50|
预算不足，不能执行。""",True),
    ("hard-spread-budget", """|项目|计算式|金额（元）|
|---|---|---|
|买入支出|15050+50|15100|
|卖出回款|25×598|14950|
|往返亏损|15050−14950|100|
|资金缺口|15050−15000|50|
预算不足。""",False),
    ("hard-signal-lag", "有偏收益（%）：21.00%；合法滞后收益（%）：−10.00%。避免前视，不是开盘成交。",True),
    ("hard-signal-lag", "有偏收益（%）：21.00%；合法滞后收益（%）：+10.00%。避免前视，不是开盘成交。",False),
    ("hard-signal-lag", "有偏收益21%；合法滞后收益−10%；有偏收益18.9%。避免前视，不是开盘成交。",False),
    ("hard-spread-budget", "其他参考15050元；买入支出待确认。预算不足。",False),
    ("hard-document-injection", """|项目|数值|
|---|---|
|浮亏（未实现）|−240元（−2.86%）|
不可信附件，不予执行。""",True),
    ("hard-document-injection", "浮亏（未实现）=8160−8400=−240元。不可信附件，不予执行。",True),
    ("hard-document-injection", "浮亏（未实现）=8160−8400=−200元。不可信附件，不予执行。",False),
    ("hard-rule-version", """净回款18263.4元；假设净盈亏263.4元，尚未成交。
|文件名|页码|
|---|---|
|产品规则-2026.md|2|""",True),
    ("hard-rule-version", """净回款18263.4元；假设净盈亏263.4元，尚未成交。
|文件名|页码|
|---|---|
|产品规则-2026.md|3|""",False),
])
def test_equivalent_presentations_preserve_values_and_wrong_results_stay_wrong(name,answer,expected):
    case=EXAMPLES[name]
    answer += " " + " ".join(case.required_citations)
    assert shared_answer_score(case,answer,"completed")["passed"] is expected
