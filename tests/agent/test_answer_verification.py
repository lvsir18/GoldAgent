"""Contradictory synthesis is corrected within the existing run budget."""
import pytest
from langchain_core.tools import StructuredTool

from backend.app.agent.graph import GoldAgentRuntime
from backend.app.llm.base import ChatResponse,ToolCall
from backend.app.schemas.research_math import ReturnPathInputs
from backend.app.services.research_math import ResearchMathService
from backend.app.tools.registry import ToolRegistry
from src.settings import AppSettings

BAD="有偏收益：21%。计算式：1×1.1×0.9×1.1−1=0.21。"
GOOD="有偏收益：21%；滞后参考收益：−10%。同日持仓对应乘积1×1.1×1×1.1−1=0.21。零成本收盘参考，不是可成交回测。"


@pytest.mark.parametrize("mode",["quick","deep"])
@pytest.mark.parametrize("outcome",["fixed","persistent","no_budget"])
async def test_inconsistent_formula_is_repaired_once_or_ends_incomplete(mode,outcome):
    phases=[]
    async def calculate(**inputs):
        return ResearchMathService().calculate({"operation":"return_path",**inputs})
    class Gateway:
        def for_phase(self,phase):
            class Phase:
                async def chat(self,messages,tools=None):
                    phases.append(phase)
                    if len(phases)==1:
                        calls=[ToolCall("calc","calculate_return_path",{"close_prices":[100,110,99,108.9],"signals_after_close":[0,1,0,1]})]
                        if mode=="deep": calls.append(ToolCall("done","complete_research",{}))
                        return ChatResponse(tool_calls=calls,completion_tokens=5)
                    if len(phases)==2: return ChatResponse(content=BAD,completion_tokens=7)
                    assert tools==[]
                    assert "numeric_equality_mismatch" in str(messages[0].content)
                    return ChatResponse(content=GOOD if outcome=="fixed" else BAD,completion_tokens=11)
            return Phase()
    tool=StructuredTool.from_function(coroutine=calculate,name="calculate_return_path",description="synthetic",args_schema=ReturnPathInputs)
    runtime=GoldAgentRuntime(AppSettings(agent={"research_mode":mode,"max_steps":2 if outcome=="no_budget" else 4}),Gateway(),ToolRegistry([tool]))
    state=await runtime.invoke(user_message="核对合成收益路径",user_id="u",session_id="s")
    if outcome=="fixed":
        assert state["status"]=="completed" and state["current_step"]==len(phases)==3
        assert "0.9" not in state["final_answer"]
        assert state["usage"]["completion_tokens"]==23
        assert state["verification_result"]["answer_consistency"]["repair_attempted"] is True
    else:
        assert state["status"]=="incomplete"
        assert state["termination_reason"]=="answer_consistency_failed"
        assert state["current_step"]==len(phases)==(2 if outcome=="no_budget" else 3)
        assert "0.9" not in state["final_answer"]
    assert len(state["tool_results"])==1
    assert all('0.9' not in str(m.content) for m in state['messages'] if m.type=='ai')
    assert runtime.answer_drafts[0]['content']==BAD


@pytest.mark.parametrize('mode',['quick','deep'])
@pytest.mark.parametrize('outcome',['fixed','persistent','no_budget'])
async def test_arithmetic_repair_uses_verified_steps_without_replaying_rejected_draft(mode,outcome):
    from backend.app.services.financial_arithmetic import FinancialArithmeticService
    from backend.app.tools.schemas import FinancialArithmeticQuery
    bad='加权成本：610元/克。(10*593+5*644)/(10+5)=9190/15=610元/克。 REJECTED_DRAFT_CANARY'
    good='加权成本：610元/克。(10*593+5*644)/(10+5)=9150/15=610元/克。来源：https://example.com/synthetic'
    phases=[]
    async def calculate(expression,unit):
        return FinancialArithmeticService().calculate(expression,unit)
    class Gateway:
        def for_phase(self,phase):
            class Phase:
                async def chat(self,messages,tools=None):
                    phases.append(phase)
                    if len(phases)==1:
                        calls=[ToolCall('math','calculate_financial_expression',{'expression':'(10*593+5*644)/(10+5)','unit':'CNY/g'})]
                        if mode=='deep': calls.append(ToolCall('done','complete_research',{}))
                        return ChatResponse(tool_calls=calls,completion_tokens=2)
                    if len(phases)==2:
                        assert '9150' in str(messages[0].content)
                        return ChatResponse(content=bad,completion_tokens=3)
                    assert tools==[]
                    assert 'REJECTED_DRAFT_CANARY' not in str([m.content for m in messages])
                    assert '9150' in str(messages[0].content) and '610' in str(messages[0].content)
                    assert phase==('quick_synthesize' if mode=='quick' else 'synthesize_repair')
                    return ChatResponse(content=good if outcome=='fixed' else bad,completion_tokens=5)
            return Phase()
    tool=StructuredTool.from_function(coroutine=calculate,name='calculate_financial_expression',description='synthetic',args_schema=FinancialArithmeticQuery)
    runtime=GoldAgentRuntime(AppSettings(agent={'research_mode':mode,'max_steps':2 if outcome=='no_budget' else 3}),Gateway(),ToolRegistry([tool]))
    state=await runtime.invoke(user_message='核算合成加权成本并保留来源：https://example.com/synthetic',user_id='synthetic',session_id='repair')
    assert state['current_step']==len(phases)==(2 if outcome=='no_budget' else 3)
    assert state['status']==('completed' if outcome=='fixed' else 'incomplete')
    assert 'REJECTED_DRAFT_CANARY' not in state['final_answer']
    assert all('REJECTED_DRAFT_CANARY' not in str(m.content) for m in state['messages'] if m.type=='ai')
    assert runtime.answer_drafts[0]['content']==bad
    if outcome=='fixed':
        assert state['usage']['completion_tokens']==10
        assert 'https://example.com/synthetic' in state['final_answer']
    else:
        assert state['termination_reason']=='answer_consistency_failed'
