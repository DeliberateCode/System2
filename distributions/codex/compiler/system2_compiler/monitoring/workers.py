"""Translate native tool boundaries into observations and queued advisory context."""

import json
import os
import re
import stat


def codex_path(event):
    """Only the child's session_meta header, never transcript entries or messages."""
    path = event.get('transcript_path')
    if not isinstance(path, str) or not os.path.isabs(path):
        return None
    try:
        if os.name == 'nt':
            from .windows import metadata
            fd = metadata(path)
        else:
            fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(fd, 'rb') as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or (os.name != 'nt' and info.st_uid != os.getuid()):
                return None
            header = json.loads(stream.readline(256 * 1024))
        meta = header['payload']
        if (header['type'] == 'session_meta' and meta['session_id'] == event['session_id']
                and meta['id'] == event['agent_id'] and isinstance(meta.get('agent_path'), str)):
            return meta['agent_path']
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def codex_scope(path):
    # The lead explicitly declares both objective and limits in a native V2
    # task name. Neither a role nor an arbitrary task label is an assignment.
    match = re.fullmatch(r's2_([a-z0-9]+(?:_[a-z0-9]+)*)__([a-z0-9]+(?:_[a-z0-9]+)*)',
                         path.rsplit('/', 1)[-1])
    if match:
        return '; '.join(part.replace('_', ' ') for part in match.groups())


class Workers:
    def __init__(self, run, host, root):
        self.run, self.host, self.root = run, host, root
        run.lead = root
        self.handoffs = {}
        self.scopes = {}
        self.pending_paths = {}
        self.turns = {}
        self.children = 0

    def handle(self, event):
        if self.host in ('claude', 'codex') and event['session_id'] != self.root:
            return
        if self.host == 'pi':
            return self.pi(event)
        if self.host == 'agy':
            return self.agy(event)
        return self.tool_hook(event)

    def tool_hook(self, event):
        name = event['hook_event_name']
        key = event.get('agent_id') or self.root
        turn = event.get('turn_id')
        role = event.get('agent_type')
        child = key != self.root
        codex = self.host == 'codex'
        if name in ('UserPromptSubmit', 'SubagentStart'):
            self.turns[key] = turn
            self.pending_paths.pop(key, None)
            if codex and child:
                # V2 initial mail skips UserPromptSubmit. Never substitute the
                # parent's task or an agent role while waiting for identity.
                task = event.get('prompt') if name == 'UserPromptSubmit' else None
                worker = self.run.start(key, task or 'Scope unavailable')
                if not task and worker:
                    worker.wait('scope')
                    self.bind_scope(worker, event)
            else:
                prompts = self.handoffs.get(role, {})
                task = next(iter(prompts.values())) if len(prompts) == 1 else role
                if child and name == 'UserPromptSubmit':
                    task = event.get('prompt') or task
                self.run.start(key, task if child else self.run.assignment)
            return
        if turn and self.turns.get(key) not in (None, turn):
            return
        if name in ('SessionEnd', 'Interrupt', 'StopFailure') and not child:
            self.run.clear()
            self.handoffs.clear()
            self.scopes.clear()
            self.pending_paths.clear()
            return
        if name in ('Stop', 'SubagentStop', 'SessionEnd', 'Interrupt', 'StopFailure'):
            self.run.stop(key, cancel=name not in ('Stop', 'SubagentStop'))
            self.turns.pop(key, None)
            self.pending_paths.pop(key, None)
            return
        worker = self.run.workers.get(key)
        if not worker:
            return
        tool, args = event.get('tool_name'), event.get('tool_input', {})
        if codex and 'scope' in worker.waits and name == 'PreModelRequest':
            self.bind_scope(worker, event)
        if name in ('PermissionRequest', 'Elicitation') or (name == 'PreToolUse' and tool in (
                'AskUserQuestion', 'ExitPlanMode', 'Agent', 'Task', 'request_user_input')):
            worker.wait('batch')
            if name == 'PreToolUse' and tool in ('Agent', 'Task'):
                call = event.get('tool_use_id', tool)
                self.handoffs.setdefault(args.get('subagent_type'), {})[call] = args.get('prompt')
            return
        # Neither PermissionRequest carries a tool-call ID. Wait for a
        # resolved batch, not an unrelated tool completion or a missing denial.
        if name in ('PostToolBatch', 'PreModelRequest'):
            worker.wait('batch', False)
            for call in event.get('tool_calls', []):
                if call['tool_name'] in ('Agent', 'Task'):
                    role = call['tool_input'].get('subagent_type')
                    self.handoffs.get(role, {}).pop(call['tool_use_id'], None)
            # Claude accepts additionalContext here; Codex PreModelRequest does not.
            return worker.take() if name == 'PostToolBatch' else None
        if name in ('PostToolUse', 'PostToolUseFailure'):
            # No opaque Codex handoff bodies or embedded conversation histories.
            if tool in ('Agent', 'Task'):
                return
            if codex and tool and tool.endswith(('spawn_agent', 'send_message', 'followup_task',
                                                'wait_agent', 'send_input', 'resume_agent', 'close_agent')):
                if name == 'PostToolUse' and tool in ('spawn_agent', 'collaborationspawn_agent'):
                    self.record_scope(args, event.get('tool_response'))
                return worker.take()
            result = event.get('error', event.get('tool_response'))
            failed = name == 'PostToolUseFailure'
            if codex and isinstance(result, dict):
                failed = result.get('exit_code', 0) != 0
            worker.observe(tool, args, result, failed=failed)
        return worker.take()

    def bind_scope(self, worker, event):
        path = codex_path(event)
        if path:
            task = self.scopes.pop(path, None)
            if task:
                worker.task = task
                worker.wait('scope', False)
                return
            self.pending_paths[worker.key] = path
        if event['hook_event_name'] == 'PreModelRequest' and not worker.revision:
            self.run.notice = 'Codex specialist monitoring paused: no verified task scope.'

    def record_scope(self, args, result):
        # Only a deliberately shared line, never the rest of the spawn body.
        try:
            path = (json.loads(result) if isinstance(result, str) else result)['task_name']
        except (ValueError, KeyError, TypeError):
            return
        if not isinstance(path, str) or not path.startswith('/root/') or not isinstance(args, dict):
            return
        if path.rsplit('/', 1)[-1] != args.get('task_name'):
            return
        scope = codex_scope(path)
        message = args.get('message')
        if isinstance(message, str) and message.startswith('System2 scope: '):
            scope = message.partition('\n')[0].removeprefix('System2 scope: ').strip()
        if not scope or len(scope) > 1200:
            return
        for key, pending in self.pending_paths.items():
            if pending == path:
                worker = self.run.workers[key]
                worker.task = scope
                worker.wait('scope', False)
                del self.pending_paths[key]
                return
        self.scopes[path] = scope

    def agy(self, event):
        key, name = event['conversationId'], event['hookEventName']
        worker = self.run.workers.get(key)
        if name == 'Stop':
            # A lead may stop its own loop before a spawned child first runs.
            terminal = event.get('terminationReason') in ('USER_CANCELED', 'ERROR')
            if key == self.root:
                if terminal or event.get('fullyIdle') is not False:
                    self.handoffs.clear()
                if terminal or event.get('fullyIdle') is True:
                    self.run.clear()
                    return
            self.run.stop(key, cancel=terminal)
            self.handoffs.pop(key, None)
        elif name == 'PreInvocation':
            handoff = self.handoffs.pop(key, None)
            prompt = self.run.assignment if key == self.root else (event.get('lastUserInput') or handoff)
            if not worker or (prompt and prompt != worker.task):
                worker = self.run.start(key, prompt or 'Scope unavailable')
                if not prompt:
                    worker.wait('scope')
            # No separate permission event; schedule only during model work.
            worker.wait('tools', False)
            return worker.take()
        elif worker:
            call = event['toolCall']
            worker.wait('tools')
            if name == 'PostToolUse':
                # agy 1.6.7 leaves lastUserInput empty in native children.
                if call['name'] == 'invoke_subagent':
                    if not event.get('error'):
                        self.agy_handoff(call['args'].get('Prompt'), event.get('result'))
                    return
                worker.observe(call['name'], call.get('args'), [event.get('error'), event.get('result')],
                               failed=bool(event.get('error')))

    def agy_handoff(self, prompt, result):
        if not isinstance(prompt, str) or not prompt.strip() or not isinstance(result, str):
            return
        try:
            # Native response contains a JSON object between two prose lines.
            data, _ = json.JSONDecoder().raw_decode(result, result.index('{'))
            child = data['conversationId']
        except (ValueError, TypeError, KeyError):
            return
        if not isinstance(child, str) or not child or child == self.root:
            return
        worker = self.run.workers.get(child)
        if not worker:
            self.handoffs[child] = prompt
        elif 'scope' in worker.waits:
            worker.task = prompt
            worker.wait('scope', False)

    def pi(self, event):
        key, name = event['session'], event['name']
        if name == 'start':
            if key != self.root:
                lead = self.run.workers.get(self.root)
                if not lead or not any(w.startswith('subagent:') for w in lead.waits) or not event['prompt'].startswith('Task: '):
                    return
                self.children += 1
            self.run.start(key, event['prompt'] if key != self.root else self.run.assignment)
        elif name == 'stop':
            self.run.stop(key)
        elif worker := self.run.workers.get(key):
            if name == 'tool':
                if event['tool'] != 'subagent':
                    result = event['result']
                    worker.observe(event['tool'], event['args'], result, failed=result.get('error'))
            elif name in ('wait', 'resume'):
                reason = event['reason']
                if reason.startswith('subagent:') and name == 'wait' and not any(
                        w.startswith('subagent:') for w in worker.waits):
                    self.children = 0
                worker.wait(reason, name == 'wait')
                if reason.startswith('subagent:') and name == 'resume' and not self.children and not any(
                        w.startswith('subagent:') for w in worker.waits):
                    self.run.notice = 'Pi specialist monitoring unavailable; check child extension discovery.'
            elif name == 'context':
                return worker.take()
