"""Local AG-UI stream and MCP Apps host for case investigations."""
from __future__ import annotations

import asyncio
import json
import uuid
from pathlib import Path

import ag_ui.core as events
from ag_ui.core import RunAgentInput
from ag_ui.encoder import EventEncoder
from mcp import Client
from starlette.applications import Starlette
from starlette.responses import HTMLResponse, JSONResponse, StreamingResponse
from starlette.routing import Route

from student_agent.config import Settings
from student_agent.contracts import Contracts
from student_agent.mcp_gateway import connect_gateway
from student_agent.resilience import ResilientGateway
from student_agent.trace import TraceWriter
from student_agent.workflow import solve_case

from .review import ROOT, build_review_server, valid_id


def event(kind: str, **kwargs) -> dict:
    cls = getattr(events, ''.join(part.title() for part in kind.lower().split('_')) + 'Event')
    return cls(**kwargs).model_dump(by_alias=True, exclude_none=True, mode='json')


class ObservingGateway:
    def __init__(self, inner, queue):
        self.inner, self.queue = inner, queue

    async def call(self, tool_name, *, case_id, **args):
        tid = uuid.uuid4().hex
        retries = self.inner.stats.retries
        self.queue.put_nowait(event('TOOL_CALL_START', toolCallId=tid, toolCallName=tool_name))
        self.queue.put_nowait(event('TOOL_CALL_ARGS', toolCallId=tid,
                                   delta=json.dumps({'case_id': case_id, **args})))
        try:
            result = await self.inner.call(tool_name, case_id=case_id, **args)
        except Exception:
            self.queue.put_nowait(event('TOOL_CALL_END', toolCallId=tid))
            self.queue.put_nowait(event('TOOL_CALL_RESULT', toolCallId=tid,
                                       messageId=uuid.uuid4().hex, role='tool',
                                       content=json.dumps({'status': 'unavailable'})))
            raise
        self.queue.put_nowait(event('TOOL_CALL_END', toolCallId=tid))
        self.queue.put_nowait(event('TOOL_CALL_RESULT', toolCallId=tid,
                                   messageId=uuid.uuid4().hex, role='tool', content=json.dumps({
                                       'evidence_ref': result['evidence_ref'],
                                       'domain': result['domain'],
                                       'found': result['data'].get('found', True),
                                       'retries': self.inner.stats.retries - retries,
                                   })))
        return result


class ObservingTrace:
    def __init__(self, inner, queue):
        self.inner, self.queue = inner, queue
        self.contracts = inner.contracts
        self.steps = {}

    def emit(self, **kwargs):
        saved = self.inner.emit(**kwargs)
        if saved['event_type'] == 'task_assigned':
            name = f"{saved['target']}:{saved['event_id']}"
            self.steps[saved['target']] = name
            self.queue.put_nowait(event('STEP_STARTED', stepName=name))
        elif saved['event_type'] == 'handoff' and saved['actor'] in self.steps:
            self.queue.put_nowait(event('STEP_FINISHED', stepName=self.steps.pop(saved['actor'])))
        summary = {k: saved.get(k) for k in (
            'event_id', 'actor', 'event_type', 'decision_code', 'occurred_at',
        )}
        self.queue.put_nowait(event('STATE_DELTA', delta=[{
            'op': 'add', 'path': '/timeline/-', 'value': summary,
        }]))
        return saved


def answer(output: dict, question: str) -> str:
    question = question.lower()
    if any(word in question for word in ('tiền', 'hoàn', 'refund', 'bao nhiêu')):
        return f"Đề nghị hoàn {output['financial_resolution']['recommended_refund_brl']:.2f} BRL."
    if any(word in question for word in ('ai ', 'trách nhiệm', 'responsib')):
        return 'Bên chịu trách nhiệm: ' + json.dumps(
            output['root_cause_analysis']['responsible_parties'], ensure_ascii=False)
    if any(word in question for word in ('bằng chứng', 'evidence', 'nguồn')):
        return 'Evidence đã dùng: ' + ', '.join(output['evidence_refs'])
    return f"Kết luận: {output['assessment']['primary_issue']}. " \
        f"Confidence: {output['assessment']['confidence']}. Chỉ trả lời từ output hiện có."


class AgentService:
    def __init__(self, root: Path = ROOT, solver=solve_case):
        self.root, self.solver = root, solver
        self.outputs: dict[str, dict] = {}

    async def stream(self, body: dict):
        queue = asyncio.Queue()
        thread = body.get('threadId', '')
        run = body.get('runId', uuid.uuid4().hex)

        async def work():
            queue.put_nowait(event('RUN_STARTED', threadId=thread, runId=run))
            try:
                parsed = RunAgentInput.model_validate({
                    'threadId': thread, 'runId': run, 'messages': [], 'state': {},
                    'tools': [], 'context': [], 'forwardedProps': {}, **body,
                })
                props = parsed.forwarded_props or {}
                cid = props.get('case_id')
                if cid:
                    valid_id(cid)
                    case = json.loads((self.root / 'inputs' / f'{cid}.json').read_text('utf-8'))
                    queue.put_nowait(event('STATE_SNAPSHOT', snapshot={
                        'timeline': [], 'output': None, 'status': 'running',
                    }))
                    settings = Settings.load(self.root)
                    contracts = Contracts(self.root / 'contracts/schemas')
                    async with connect_gateway(settings.mcp_endpoint, settings.team_api_key,
                                               contracts) as raw:
                        gateway = ResilientGateway(raw)
                        await gateway.list_tools()
                        trace = ObservingTrace(TraceWriter(
                            self.root / 'traces' / 'agui-trace.jsonl', contracts), queue)
                        trace.emit(case_id=cid, event_type='case_received', actor='coordinator')
                        output = await self.solver(case, ObservingGateway(gateway, queue), trace)
                        trace.emit(case_id=cid, event_type='case_finalized', actor='coordinator')
                    self.outputs[thread] = output
                    queue.put_nowait(event('STATE_DELTA', delta=[
                        {'op': 'replace', 'path': '/output', 'value': output},
                        {'op': 'replace', 'path': '/status', 'value': 'done'},
                    ]))
                    text = answer(output, 'kết luận')
                else:
                    output = self.outputs.get(thread)
                    if not output:
                        raise ValueError('Hãy điều tra một case trước khi hỏi tiếp.')
                    message = body.get('messages', [])[-1] if body.get('messages') else {}
                    text = answer(output, message.get('content', ''))
                mid = uuid.uuid4().hex
                queue.put_nowait(event('TEXT_MESSAGE_START', messageId=mid, role='assistant'))
                queue.put_nowait(event('TEXT_MESSAGE_CONTENT', messageId=mid, delta=text))
                queue.put_nowait(event('TEXT_MESSAGE_END', messageId=mid))
                queue.put_nowait(event('RUN_FINISHED', threadId=thread, runId=run))
            except Exception as exc:
                # Do not expose upstream errors, URLs or credentials to the frontend.
                leaf = exc
                while isinstance(leaf, BaseExceptionGroup) and leaf.exceptions:
                    leaf = leaf.exceptions[0]
                queue.put_nowait(event(
                    'RUN_ERROR', message=f'Điều tra không hoàn tất: {type(leaf).__name__}',
                ))
            finally:
                queue.put_nowait(None)

        task = asyncio.create_task(work())
        try:
            while (item := await queue.get()) is not None:
                yield item
        finally:
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)


def create_app(root: Path = ROOT, solver=solve_case) -> Starlette:
    service, review_server = AgentService(root, solver), build_review_server(root)

    async def index(request):
        return HTMLResponse((ROOT / 'advanced' / 'index.html').read_text('utf-8'))

    async def run(request):
        data = await request.json()
        async def stream():
            encoder = EventEncoder()
            async for item in service.stream(data):
                cls = getattr(events, ''.join(p.title() for p in item['type'].lower().split('_'))
                              + 'Event')
                yield encoder.encode(cls.model_validate(item))
        return StreamingResponse(stream(), media_type='text/event-stream')

    async def review_api(request):
        try:
            cid = valid_id(request.path_params['cid'])
            async with Client(review_server) as client:
                result = await client.call_tool('review_case', {'case_id': cid})
            if result.is_error:
                raise ValueError('Review failed')
            return JSONResponse(result.structured_content)
        except (ValueError, OSError):
            return JSONResponse({'error': 'Case không hợp lệ hoặc chưa có output'}, status_code=400)

    async def flag_api(request):
        try:
            data = await request.json()
            valid_id(data['case_id'])
            async with Client(review_server) as client:
                result = await client.call_tool('flag_case', data)
            if result.is_error:
                raise ValueError('Flag rejected')
            return JSONResponse(result.structured_content)
        except (ValueError, KeyError):
            return JSONResponse({'error': 'Yêu cầu đánh dấu không hợp lệ'}, status_code=400)

    async def review_html(request):
        return HTMLResponse((ROOT / 'advanced' / 'review.html').read_text('utf-8'))

    return Starlette(routes=[Route('/', index), Route('/run', run, methods=['POST']),
                            Route('/review/{cid}', review_api),
                            Route('/flag', flag_api, methods=['POST']),
                            Route('/review-app', review_html)])


app = create_app()
