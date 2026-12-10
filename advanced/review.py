"""Read-only case review MCP App; flags are stored separately from results."""
from __future__ import annotations

import json
import re
import threading
from datetime import UTC, datetime
from pathlib import Path

from mcp.server import MCPServer
from mcp.server.apps import Apps
from mcp.types import CallToolResult, TextContent

from student_agent.cases import CASE_ID_PATTERN

ROOT = Path(__file__).resolve().parents[1]
URI = 'ui://case-review/review.html'
REASON = re.compile(r'^[A-Z][A-Z0-9_]{2,79}$')


def valid_id(case_id: str) -> str:
    if not CASE_ID_PATTERN.fullmatch(case_id):
        raise ValueError('Invalid case_id')
    return case_id


class ReviewStore:
    def __init__(self, root: Path):
        self.root = root
        self.lock = threading.Lock()

    def cases(self) -> list[str]:
        return sorted(p.stem for p in (self.root / 'outputs').glob('*.json')
                      if CASE_ID_PATTERN.fullmatch(p.stem))

    def review(self, case_id: str) -> dict:
        valid_id(case_id)
        output = json.loads((self.root / 'outputs' / f'{case_id}.json').read_text('utf-8'))
        timeline = []
        owners: dict[str, set[str]] = {}
        for line in (self.root / 'traces' / 'trace.jsonl').read_text('utf-8').splitlines():
            event = json.loads(line)
            if event['case_id'] != case_id:
                continue
            timeline.append({key: event.get(key) for key in (
                'actor', 'event_type', 'decision_code', 'occurred_at',
            )})
            if event['event_type'] == 'tool_result_consumed':
                for ref in event.get('evidence_refs', []):
                    owners.setdefault(ref, set()).add(event['actor'])
        return {
            'case_id': case_id, 'assessment': output['assessment'],
            'financial_resolution': output['financial_resolution'],
            'responsible_parties': output['root_cause_analysis']['responsible_parties'],
            'data_conflicts': output['data_conflicts'], 'timeline': timeline,
            'evidence_refs': [{'ref': ref, 'agents': sorted(owners.get(ref, set())),
                               'linked': bool(owners.get(ref))}
                              for ref in output['evidence_refs']],
        }

    def flags(self) -> list[dict]:
        path = self.root / 'review' / 'flags.jsonl'
        return [json.loads(line) for line in path.read_text('utf-8').splitlines()] \
            if path.exists() else []

    def flag(self, case_id: str, reason_code: str) -> dict:
        valid_id(case_id)
        if not REASON.fullmatch(reason_code):
            raise ValueError('Invalid reason_code')
        if case_id not in self.cases():
            raise ValueError('Case output not found')
        with self.lock:
            existing = next((f for f in self.flags() if f['case_id'] == case_id
                             and f['reason_code'] == reason_code), None)
            if existing:
                return {**existing, 'created': False}
            flag = {'case_id': case_id, 'reason_code': reason_code,
                    'at': datetime.now(UTC).isoformat()}
            path = self.root / 'review' / 'flags.jsonl'
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open('a', encoding='utf-8') as stream:
                stream.write(json.dumps(flag) + '\n')
            return {**flag, 'created': True}


def build_review_server(root: Path = ROOT) -> MCPServer:
    store = ReviewStore(root)
    apps = Apps()
    apps.add_html_resource(URI, (ROOT / 'advanced' / 'review.html').read_text('utf-8'))

    @apps.tool(resource_uri=URI)
    def review_case(case_id: str) -> CallToolResult:
        data = store.review(case_id)
        assessment = data['assessment']
        refund = data['financial_resolution']['recommended_refund_brl']
        return CallToolResult(
            content=[TextContent(text=f"{case_id}: {assessment['primary_issue']}; "
                                 f"refund BRL {refund}")],
            structuredContent=data,
        )

    @apps.tool(resource_uri=URI, visibility=['app'])
    def flag_case(case_id: str, reason_code: str) -> CallToolResult:
        data = store.flag(case_id, reason_code)
        return CallToolResult(content=[TextContent(text='Case flagged')], structuredContent=data)

    def list_cases() -> CallToolResult:
        data = {'case_ids': store.cases()}
        return CallToolResult(content=[TextContent(text=json.dumps(data))], structuredContent=data)

    def list_flagged() -> CallToolResult:
        data = {'flags': store.flags()}
        return CallToolResult(content=[TextContent(text=json.dumps(data))], structuredContent=data)

    server = MCPServer('case-review', extensions=[apps])
    server.add_tool(list_cases)
    server.add_tool(list_flagged)
    return server


if __name__ == '__main__':
    build_review_server().run()
