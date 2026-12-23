import json
import httpx2
import pytest
from app.services.agent.web_diagnostics import create_deepseek_model, run_web_diagnostics
from app.services.agent.tool_contract import ProfileNameArguments, Tool, ToolResult, profile_tool_definition
from app.services.agent.tool_registry import ToolRegistry
from qa_budget_transport import CountingTransport,install_sync_guard


def registry():
    r=ToolRegistry();r.register(Tool(profile_tool_definition('check_local_proxy','Check local proxy'),ProfileNameArguments,
      lambda args:ToolResult('check_local_proxy',True,{'evidence':[{'id':'connection.proxy.tcp','category':'connection','name':'fixture','status':'FAIL','detail':'fixture','error_code':'LOCAL_PROXY_REFUSED','http_status':None}]})))
    return r


def response(request,n,final_at=None,status=200,usage_override=None):
    name='DiagnosisOutput' if final_at==n else 'check_local_proxy'
    args={'summary':'Proxy is unavailable','verdict':'fault','diagnosis_stage':'connection.proxy.tcp','evidence_ids':['connection.proxy.tcp'],'possible_causes':[],'recommended_actions':['Check local proxy listener'],'confidence':'high'} if final_at==n else {'profile_name':'selected_profile'}
    usage={'prompt_tokens':100+n,'completion_tokens':20+n,'total_tokens':120+2*n} if usage_override is None else usage_override
    body={'id':f'fixture-{n}','object':'chat.completion','created':n,'model':'deepseek-flash','choices':[{'index':0,'finish_reason':'tool_calls','message':{'role':'assistant','content':None,'tool_calls':[{'id':f'call-{n}','type':'function','function':{'name':name,'arguments':json.dumps(args)}}]}}],'usage':usage}
    if status!=200:body={'error':{'message':'fixture private marker'}}
    return httpx2.Response(status,json=body,request=request)


def run_case(*, final_at=None,graph_limit=3,status=200,usage_override=None):
    actual=[]
    def send(request):
        actual.append('arrived') # Never persist request/body or auth header
        data=json.loads(request.content)
        assert data['tool_choice']=='auto' and data['model']=='deepseek-flash'
        assert request.url.host=='api.deepseek.com'
        return response(request,len(actual),final_at,status,usage_override)
    model=create_deepseek_model('fixture-only-no-real-key')
    guard=install_sync_guard(model,httpx2.MockTransport(send),3)
    try:r=run_web_diagnostics(registry(),model,'qa-profile','Check local proxy','fixture-only-no-real-key',max_model_calls=graph_limit)
    finally:model.root_client.close()
    return r,guard.report(),len(actual)


def test_exact_three_with_real_factory_and_usage():
    r,report,n=run_case(final_at=3)
    assert r.status=='completed',r.error_code
    assert r.diagnosis.verdict=='fault' and r.diagnosis.diagnosis_stage=='connection.proxy.tcp'
    assert n==report['dispatched']==3 and report['blocked_budget']==0
    assert report['usage_records']==[{'prompt_tokens':101,'completion_tokens':21,'total_tokens':122},{'prompt_tokens':102,'completion_tokens':22,'total_tokens':124},{'prompt_tokens':103,'completion_tokens':23,'total_tokens':126}]
    assert report['complete_usage_totals']=={'prompt_tokens':306,'completion_tokens':66,'total_tokens':372}


def test_fourth_blocked_by_graph_middleware():
    r,report,n=run_case(final_at=4,graph_limit=3)
    assert r.status=='failed' and r.error_code=='AGENT_MAX_STEPS'
    assert n==report['dispatched']==3 and report['blocked_budget']==0


def test_fourth_blocked_at_sdk_transport_even_when_graph_allows_more():
    r,report,n=run_case(final_at=4,graph_limit=4)
    assert r.status=='failed' and r.error_code=='AGENT_MODEL_CONNECTION_FAILED',(r.status,r.error_code,report)
    assert n==report['dispatched']==3 and report['blocked_budget']==1
    assert report['complete_usage_totals']['total_tokens']==372


def test_http_error_not_retried():
    r,report,n=run_case(status=429)
    assert r.error_code=='AGENT_MODEL_RATE_LIMITED'
    assert n==report['dispatched']==1 and report['missing_usage']==1
    assert report['complete_usage_totals'] is None
    assert 'private' not in str(report)

@pytest.mark.parametrize('usage',[{'prompt_tokens':True,'completion_tokens':1,'total_tokens':2},{'prompt_tokens':-1,'completion_tokens':2,'total_tokens':1},{'prompt_tokens':1,'completion_tokens':1,'total_tokens':8},{'prompt_tokens':'3','completion_tokens':1,'total_tokens':4},{'prompt_tokens':1,'completion_tokens':1,'total_tokens':2,'secret':'private-data'}])
def test_usage_only_integer_metadata(usage):
    guard=CountingTransport(httpx2.MockTransport(lambda request:response(request,1,usage_override=usage)))
    with httpx2.Client(transport=guard) as client:
        client.post('https://api.deepseek.com/chat/completions',json={})
    report=guard.report();assert 'secret' not in str(report) and 'private-data' not in str(report)
    expected={'prompt_tokens':1,'completion_tokens':1,'total_tokens':2} if 'secret' in usage else None
    assert report['usage_records']==[expected]
    assert report['missing_usage']==(0 if expected else 1)

@pytest.mark.parametrize('url',['https://api.deepseek.com.evil.test/chat/completions','http://api.deepseek.com/chat/completions','https://api.deepseek.com:444/chat/completions','https://api.deepseek.com/chat/completions?x=1','https://api.deepseek.com/models','https://token@api.deepseek.com/chat/completions'])
def test_nonofficial_requests_blocked_before_delegate(url):
    reached=[];guard=CountingTransport(httpx2.MockTransport(lambda r:reached.append('arrived')))
    with httpx2.Client(transport=guard) as client:
        with pytest.raises(httpx2.RequestError):client.post(url,json={})
    assert reached==[] and guard.report()['dispatched']==0 and guard.report()['blocked_endpoint']==1

def test_actual_api_route_requires_consent_and_invocation_budget_cannot_reset(monkeypatch):
    from qa_budget_transport import BudgetedQAInvocation
    from app.api.app import create_app
    from fastapi.testclient import TestClient
    from types import SimpleNamespace
    from unittest.mock import MagicMock
    actual=[]
    def send(request):
        actual.append('called')
        return response(request,len(actual),final_at=3)
    qa=BudgetedQAInvocation(httpx2.MockTransport(send))
    monkeypatch.setattr('app.api.routes.create_deepseek_model',qa.factory)
    monkeypatch.setattr('app.api.routes.run_web_diagnostics',qa.run)
    services=SimpleNamespace(profiles=MagicMock(),runtime_manager=MagicMock(),agent_tool_registry=registry())
    services.runtime_manager.shutdown.return_value=SimpleNamespace(completed=True)
    payload={'question':'fixture diagnostic','api_key':'fixture-only','consent':False}
    with TestClient(create_app(services=services),base_url='http://127.0.0.1:8000') as client:
        denied=client.post('/ai/diagnose/qa-profile',json=payload)
        assert denied.status_code>=400 and actual==[] and qa.guard is None
        payload['consent']=True
        approved=client.post('/ai/diagnose/qa-profile',json=payload)
        assert approved.status_code==200 and approved.json()['status']=='completed'
        assert approved.json()['diagnosis']['verdict']=='fault' and 'fixture-only' not in approved.text
        second=client.post('/ai/diagnose/qa-profile',json=payload)
        assert second.status_code>=400
    assert len(actual)==3 and qa.guard.report()['dispatched']==3 and qa.guard.report()['complete_usage_totals']['total_tokens']==372