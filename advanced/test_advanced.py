"""Bonus contracts, real in-process MCP calls and live gateway event ordering."""
import asyncio
import json
from pathlib import Path

import pytest
from mcp import Client

from advanced.agui import AgentService
from advanced.review import URI, ReviewStore, build_review_server

ROOT = Path(__file__).resolve().parents[1]


def test_review_protocol_and_flags(tmp_path):
    (tmp_path / 'outputs').mkdir()
    (tmp_path / 'traces').mkdir()
    output = json.loads((ROOT / 'outputs/L3A_MOCK_021.json').read_text('utf-8'))
    (tmp_path / 'outputs/L3A_MOCK_021.json').write_text(json.dumps(output), 'utf-8')
    (tmp_path / 'traces/trace.jsonl').write_text('', 'utf-8')

    async def scenario():
        async with Client(build_review_server(tmp_path)) as client:
            listing = await client.list_tools()
            tools = {tool.name: tool for tool in listing.tools}
            assert tools['review_case'].meta['ui']['resourceUri'] == URI
            assert tools['flag_case'].meta['ui']['visibility'] == ['app']
            resource = await client.read_resource(URI)
            assert resource.contents[0].mime_type == 'text/html;profile=mcp-app'
            review = await client.call_tool('review_case', {'case_id': 'L3A_MOCK_021'})
            assert all(not ref['linked'] for ref in review.structured_content['evidence_refs'])
            bad = await client.call_tool('review_case', {'case_id': '../secrets'})
            assert bad.is_error
            for _ in range(2):
                result = await client.call_tool('flag_case', {
                    'case_id': 'L3A_MOCK_021', 'reason_code': 'REFUND_RECHECK',
                })
                assert not result.is_error
            flags = await client.call_tool('list_flagged', {})
            assert len(flags.structured_content['flags']) == 1
    asyncio.run(scenario())
    assert len(ReviewStore(tmp_path).flags()) == 1


def test_agui_order_state_and_followup():
    async def scenario():
        service = AgentService()
        rows = [row async for row in service.stream({
            'threadId': 'test-flow', 'runId': 'run-1',
            'forwardedProps': {'case_id': 'L3A_MOCK_021'},
        })]
        assert rows[0]['type'] == 'RUN_STARTED'
        assert rows[-1]['type'] == 'RUN_FINISHED', rows
        state, tools, messages, steps = {}, {}, {}, set()
        for row in rows:
            kind = row['type']
            if kind == 'STATE_SNAPSHOT':
                state = row['snapshot']
            if kind == 'STATE_DELTA':
                for patch in row['delta']:
                    if patch['path'] == '/timeline/-':
                        state['timeline'].append(patch['value'])
                    else:
                        state[patch['path'][1:]] = patch['value']
            if kind.startswith('TOOL_CALL_'):
                tools.setdefault(row['toolCallId'], []).append(kind)
            if kind.startswith('TEXT_MESSAGE_'):
                messages.setdefault(row['messageId'], []).append(kind)
            if kind == 'STEP_STARTED':
                assert row['stepName'] not in steps
                steps.add(row['stepName'])
            if kind == 'STEP_FINISHED':
                steps.remove(row['stepName'])
        assert not steps
        for sequence in tools.values():
            assert sequence == ['TOOL_CALL_START', 'TOOL_CALL_ARGS', 'TOOL_CALL_END',
                                'TOOL_CALL_RESULT']
        for sequence in messages.values():
            assert sequence == ['TEXT_MESSAGE_START', 'TEXT_MESSAGE_CONTENT', 'TEXT_MESSAGE_END']
        assert state['status'] == 'done'
        assert state['output']['case_id'] == 'L3A_MOCK_021'
        assert {'case_received', 'task_assigned', 'handoff', 'verification_completed',
                'case_finalized'} <= {r['event_type'] for r in state['timeline']}
        followup = [row async for row in service.stream({
            'threadId': 'test-flow', 'runId': 'run-2', 'messages': [
                {'id': 'q1', 'role': 'user', 'content': 'Hoàn bao nhiêu?'},
            ],
        })]
        amount = state['output']['financial_resolution']['recommended_refund_brl']
        assert any(f'{amount:.2f} BRL' in r.get('delta', '') for r in followup)
    asyncio.run(scenario())


def test_agui_solver_failure_has_terminal_error():
    async def broken(*args):
        raise NotImplementedError('test-only failure')

    async def scenario():
        rows = [row async for row in AgentService(solver=broken).stream({
            'threadId': 'broken', 'runId': 'run-3',
            'forwardedProps': {'case_id': 'L3A_MOCK_021'},
        })]
        assert rows[0]['type'] == 'RUN_STARTED'
        assert rows[-1]['type'] == 'RUN_ERROR'
        assert 'NotImplementedError' in rows[-1]['message']
        assert not any(row['type'] == 'RUN_FINISHED' for row in rows)
    asyncio.run(scenario())


@pytest.mark.parametrize('case_id', ['../secrets', 'A/B', '', '..\\env'])
def test_review_rejects_bad_paths(case_id):
    with pytest.raises(ValueError):
        ReviewStore(ROOT).review(case_id)
