"""Opt-in, best-effort MCP decision telemetry. Never dispatches a game action."""
import json
import logging
import os
from pathlib import Path
import threading
from uuid import uuid4


class DecisionTrace:
    def __init__(self, root: Path):
        self.path = root / 'mcp-trace' / f'mcp-{uuid4().hex}'
        self.sequence = 0
        self.lock = threading.Lock()

    def record(self, name, value):
        try:
            with self.lock:
                if not self.sequence:
                    self.path.mkdir(parents=True)
                    self._write('mcp-trace-scope', {'name': 'MCP 只读规划'})
                self._write(name, value)
        except OSError as error:
            logging.getLogger(__name__).warning('MCP debug trace not saved: %s', type(error).__name__)

    def _write(self, name, value):
        n = self.sequence + 1
        dest = self.path / f'{n:05d}-{name}.json'
        temp = dest.with_suffix('.tmp')
        temp.write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')
        os.replace(temp, dest)
        self.sequence = n


def plan_evidence(ident, plan, snapshot, elapsed_ms):
    knowledge = plan.get('knowledge', {})
    return {
        'decision_id': ident,
        'identity': snapshot.get('identity'),
        'route': plan.get('route'),
        'day': plan.get('day'),
        'cash': plan.get('cash'),
        'status': plan.get('status'),
        'reason': plan.get('reason'),
        'observed': snapshot.get('available') is True,
        'consistency': snapshot.get('consistency'),
        'suggestions': plan.get('suggestions', []),
        'reference_cards': [row['id'] for row in plan.get('reference_cards', [])],
        'knowledge_status': knowledge.get('status'),
        'sources': [{k: entry.get(k) for k in ('card_id', 'id', 'title', 'heading', 'source', 'line_start', 'line_end', 'sha256')}
                    | {'excerpt': entry['body'][:600], 'excerpt_truncated': len(entry['body']) > 600}
                    for entry in knowledge.get('excerpts', [])],
        'elapsed_ms': elapsed_ms,
    }
