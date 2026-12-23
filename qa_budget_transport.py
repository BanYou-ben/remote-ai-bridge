"""R5 QA-only request budget instrumentation (never imported by product)."""
from __future__ import annotations
from threading import Lock
import httpx2

FIELDS=('prompt_tokens','completion_tokens','total_tokens')

class CountingTransport(httpx2.BaseTransport):
    def __init__(self, delegate, limit=3):
        if type(limit) is not int or not 1<=limit<=3:raise ValueError('test limit must be 1..3')
        self.delegate=delegate;self.limit=limit;self._lock=Lock()
        self.dispatched=0;self.blocked_budget=0;self.blocked_endpoint=0;self.usage=[]
    def handle_request(self,request):
        u=request.url
        # No redirects, secondary hosts, URL credentials, query parameters, or non-chat calls.
        if request.method!='POST' or u.scheme!='https' or u.host!='api.deepseek.com' or u.port not in (None,443) or u.path!='/chat/completions' or u.query or u.userinfo:
            with self._lock:self.blocked_endpoint+=1
            raise httpx2.RequestError('QA endpoint refused',request=request)
        with self._lock:
            if self.dispatched>=self.limit:
                self.blocked_budget+=1
                raise httpx2.RequestError('QA model budget exhausted before dispatch',request=request)
            self.dispatched+=1;index=len(self.usage);self.usage.append(None)
        response=self.delegate.handle_request(request)
        # Read/cache the body for SDK parsing. Persist only numeric token usage, not raw data.
        try:
            response.read()
            usage=response.json().get('usage') if 200<=response.status_code<300 else None
            if isinstance(usage,dict) and all(type(usage.get(k)) is int and 0<=usage[k]<=10**9 for k in FIELDS) and usage['total_tokens']==usage['prompt_tokens']+usage['completion_tokens']:
                with self._lock:self.usage[index]={k:usage[k] for k in FIELDS}
        except Exception:
            pass
        return response
    def close(self):self.delegate.close()
    def report(self):
        with self._lock:
            complete=[x for x in self.usage if x is not None]
            return {'dispatched':self.dispatched,'blocked_budget':self.blocked_budget,'blocked_endpoint':self.blocked_endpoint,
              'usage_records':list(self.usage),'missing_usage':self.dispatched-len(complete),
              'complete_usage_totals':{k:sum(x[k] for x in complete) for k in FIELDS} if len(complete)==self.dispatched and complete else None}

def install_sync_guard(model,delegate,limit=3):
    root=model.root_client;client=root._client
    if not isinstance(client,httpx2.Client) or type(root.max_retries) is not int or root.max_retries!=0 or model.max_retries!=0:
        raise RuntimeError('SDK client/retry configuration changed; stop before any model request')
    if not hasattr(client,'_mounts') or not hasattr(client,'_transport'):
        raise RuntimeError('SDK transport interface changed; stop before any model request')
    # Explicit route: no proxy mounts or fallback transport in this audited QA invocation.
    old=client._transport;mounted=list(client._mounts.values())
    guard=CountingTransport(delegate,limit)
    client._mounts={};client._transport=guard;client.follow_redirects=False
    seen=set()
    for t in [old]+mounted:
        if t is not None and id(t) not in seen and t is not delegate:
            seen.add(id(t));t.close()
    if client._transport is not guard or client._mounts:
        raise RuntimeError('QA transport installation failed')
    return guard

class BudgetedQAInvocation:
    """One total test invocation, not a per-request resettable budget."""
    def __init__(self, delegate, limit=3):
        self.delegate=delegate;self.limit=limit;self.guard=None;self.model=None;self._used=False;self._factory_lock=Lock()
    def factory(self,secret):
        from app.services.agent.web_diagnostics import create_deepseek_model
        with self._factory_lock:
            if self._used:raise RuntimeError('QA invocation is single-use')
            self._used=True
        self.model=create_deepseek_model(secret)
        try:self.guard=install_sync_guard(self.model,self.delegate,self.limit)
        except Exception:
            self.model.root_client.close();raise
        return self.model
    def run(self,registry,model,profile,question,secret,*,cancel_event=None):
        from app.services.agent.web_diagnostics import run_web_diagnostics
        if model is not self.model or self.guard is None:raise RuntimeError('QA invocation transport not installed')
        try:return run_web_diagnostics(registry,model,profile,question,secret,max_model_calls=self.limit,cancel_event=cancel_event)
        finally:model.root_client.close()