"""Translate native tool boundaries into observations and queued advisory context."""


class Workers:
    def __init__(self, run, host, root):
        self.run, self.host, self.root = run, host, root
        self.handoffs = {}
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
        if name in ('UserPromptSubmit', 'SubagentStart'):
            prompts = self.handoffs.get(role, {})
            task = next(iter(prompts.values())) if len(prompts) == 1 else role
            if not child:
                task = self.run.assignment
            elif name == 'UserPromptSubmit':
                task = event.get('prompt') or task
            self.turns[key] = turn
            self.run.start(key, task)
            return
        if turn and self.turns.get(key) not in (None, turn):
            return
        if name in ('SessionEnd', 'Interrupt', 'StopFailure') and not child:
            self.run.clear()
            self.handoffs.clear()
            return
        if name in ('Stop', 'SubagentStop', 'SessionEnd', 'Interrupt', 'StopFailure'):
            self.run.stop(key)
            self.turns.pop(key, None)
            return
        worker = self.run.workers.get(key)
        if not worker:
            return
        tool, args = event.get('tool_name'), event.get('tool_input', {})
        codex = self.host == 'codex'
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
            return
        if name in ('PostToolUse', 'PostToolUseFailure'):
            # No opaque Codex handoff bodies or embedded conversation histories.
            if tool in ('Agent', 'Task', 'spawn_agent', 'send_message', 'followup_task', 'wait_agent'):
                return
            result = event.get('error', event.get('tool_response'))
            failed = name == 'PostToolUseFailure'
            if codex and isinstance(result, dict):
                failed = result.get('exit_code', 0) != 0
            worker.observe(tool, args, result, failed=failed)
        return worker.take()

    def agy(self, event):
        key, name = event['conversationId'], event['hookEventName']
        worker = self.run.workers.get(key)
        if name == 'Stop':
            self.run.stop(key)
        elif name == 'PreInvocation':
            prompt = event.get('lastUserInput')
            if not worker or (key != self.root and prompt and prompt != worker.task):
                worker = self.run.start(key, prompt if key != self.root else self.run.assignment)
            # No separate permission event; schedule only during model work.
            worker.wait('tools', False)
            return worker.take()
        elif worker:
            call = event['toolCall']
            worker.wait('tools')
            if name == 'PostToolUse':
                worker.observe(call['name'], call.get('args'), [event.get('error'), event.get('result')],
                               failed=bool(event.get('error')))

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
