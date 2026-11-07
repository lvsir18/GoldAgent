import json
import pytest
from fastapi.testclient import TestClient
from langchain_core.tools import StructuredTool

from backend.app.agent.graph import GoldAgentRuntime
from backend.app.api.app import create_app
from backend.app.api.routes import agent as routes
from backend.app.llm.base import ChatResponse,ToolCall
from backend.app.schemas.research_math import ReturnPathInputs
from backend.app.services.research_math import ResearchMathService
from backend.app.tools.registry import ToolRegistry
from src.settings import AppSettings


@pytest.mark.parametrize('mode',['quick','deep'])
@pytest.mark.parametrize('fixed',[True,False])
def test_verified_answer_or_incomplete_is_saved_and_streamed_without_rejected_draft(tmp_path,monkeypatch,mode,fixed):
    async def calculate(**inputs):
        return ResearchMathService().calculate({'operation':'return_path',**inputs})
    class Gateway:
        calls=0
        async def chat(self,messages,tools=None):
            self.calls+=1
            if self.calls==1:
                calls=[ToolCall('math','calculate_return_path',{'close_prices':[100,110,99,108.9],'signals_after_close':[0,1,0,1]})]
                if mode=='deep': calls.append(ToolCall('done','complete_research',{}))
                return ChatResponse(tool_calls=calls)
            if self.calls==3 and fixed:
                assert tools==[]
                return ChatResponse(content='有偏收益：21%。1*1.1*1*1.1-1=0.21。')
            return ChatResponse(content='1*1.1*0.9*1.1-1=0.21。')
    def build(settings,**kwargs):
        tool=StructuredTool.from_function(coroutine=calculate,name='calculate_return_path',description='synthetic',args_schema=ReturnPathInputs)
        return GoldAgentRuntime(settings,Gateway(),ToolRegistry([tool]),kwargs.get('checkpointer'))
    monkeypatch.setattr(routes,'build_agent_runtime',build)
    failures=[]
    original=routes._run
    async def capture(*args,**kwargs):
        try: return await original(*args,**kwargs)
        except Exception as exc:
            failures.append(exc)
            raise
    monkeypatch.setattr(routes,'_run',capture)
    settings=AppSettings(database={'url':f"sqlite:///{tmp_path/'consistency.db'}"},security={'demo_mode':True,'jwt_secret_key':'synthetic-offline-secret'})
    with TestClient(create_app(settings)) as client:
        response=client.post('/api/v1/chat/stream',json={'message':'核对合成路径','mode':mode})
        assert not failures
        deltas=[json.loads(line[6:]).get('delta','') for line in response.text.splitlines() if line.startswith('data: ')]
        assert '0.9' not in ''.join(deltas)
        assert 'answer_consistency' not in response.text
        run=client.get('/api/v1/agent/runs').json()['data'][0]
        assert run['status']==('completed' if fixed else 'incomplete')
        state=client.get(f"/api/v1/agent/runs/{run['id']}").json()['data']['state']
        assert state['metrics']['llm_calls']==3
        assert state['metrics']['answer_consistency']['repair_attempted'] is True
        assert state['verification']['answer_consistency']['initial_issues']
        if not fixed:
            assert state['metrics']['termination_reason']=='answer_consistency_failed'
        messages=client.get(f"/api/v1/sessions/{run['session_id']}/messages").json()['data']
        assert '0.9' not in messages[-1]['content']


@pytest.mark.parametrize('cancelled',[False,True])
def test_result_processing_errors_leave_a_terminal_status_and_no_assistant_message(tmp_path,monkeypatch,cancelled):
    import asyncio
    class Gateway:
        async def chat(self,*args,**kwargs):
            return ChatResponse(content='Synthetic answer.')
    monkeypatch.setattr(routes,'build_agent_runtime',lambda settings,**kwargs:GoldAgentRuntime(settings,Gateway(),ToolRegistry([]),kwargs.get('checkpointer')))
    def failed(_):
        if cancelled: raise asyncio.CancelledError()
        raise RuntimeError('PRIVATE_SYNTHETIC_DIAGNOSTIC')
    monkeypatch.setattr(routes,'research_evidence',failed)
    settings=AppSettings(database={'url':f"sqlite:///{tmp_path/'postprocess.db'}"},security={'demo_mode':True,'jwt_secret_key':'synthetic-offline-secret'})
    with TestClient(create_app(settings)) as client:
        response=client.post('/api/v1/chat/stream',json={'message':'synthetic'})
        assert 'event: run_finished' not in response.text and 'PRIVATE_SYNTHETIC_DIAGNOSTIC' not in response.text
        run=client.get('/api/v1/agent/runs').json()['data'][0]
        assert run['status']==('cancelled' if cancelled else 'failed')
        state=client.get(f"/api/v1/agent/runs/{run['id']}").json()['data']['state']
        assert state['metrics']['stage']=='save_result'
        assert state['metrics']['termination_reason']==('cancelled' if cancelled else 'request_or_runtime_error')
        messages=client.get(f"/api/v1/sessions/{run['session_id']}/messages").json()['data']
        assert [m['role'] for m in messages]==['user']
