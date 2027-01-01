import asyncio
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import uuid
import tempfile
from unittest import IsolatedAsyncioTestCase, TestCase, mock, skipUnless

from system2_compiler.monitoring.hook import COMMAND, endpoint, handle, options
from system2_compiler.monitoring.monitors import execute, parse, review
from system2_compiler.monitoring.runtime import Review, Run
from system2_compiler.monitoring.session import owner_alive
from system2_compiler.monitoring.workers import Workers

ROOT = Path(__file__).resolve().parents[2]


NUDGE = dict(recipient='worker', evidence='exit 1', problem='untested', action='read log')


class Runtime(IsolatedAsyncioTestCase):
    async def test_only_lead_trajectory_excerpts_specialist_task(self):
        run = Run('audit', 60, 1, mock.AsyncMock())
        self.addAsyncCleanup(run.close)
        run.lead = 'lead'
        lead = run.start(run.lead, run.assignment)
        task = 'context ' * 100 + 'Do not edit files. ' + 'details ' * 100
        child = run.start('child', task)
        self.assertEqual(Review(child).request()['task'], task)
        summary = Review(lead).request()['trajectory']['specialists'][0]['task']
        self.assertNotIn('Do not edit files.', summary)

    async def test_hour_of_short_pi_delegations(self):
        loop = asyncio.get_running_loop()
        now = loop.time()
        reviews = []

        async def review(request):
            reviews.append((elapsed, request))
            return NUDGE

        run = Run('repair parser; do not publish', 900, 45, review)
        self.addAsyncCleanup(run.close)
        bridge = Workers(run, 'pi', 'lead')

        def event(name, session='lead', **fields):
            return bridge.handle(dict(name=name, session=session, **fields))

        with mock.patch.object(loop, 'time', lambda: now + elapsed), mock.patch.object(loop, 'slow_callback_duration', 120):
            elapsed = 0
            event('start', prompt=run.assignment)
            for n in range(10):
                child, task = f'child{n}', f'check stage {n}; no release'
                event('wait', reason='subagent:job')
                event('start', child, prompt='Task: ' + task)
                event('tool', child, tool='bash', args={'command': 'check parser'},
                      result=dict(error=True, text=['missing fixture']))
                await asyncio.sleep(0)
                for _ in range(6):
                    elapsed += 60
                    # Run due timers and their continuations before the next native event.
                    for _ in range(3):
                        await asyncio.sleep(0)
                self.assertIsNone(event('context'))
                event('stop', child)
                event('resume', reason='subagent:job', args=dict(task=task),
                      result=dict(error=False, text=[f'finished stage {n}']))
                message = event('context')
                if n == 2:  # 180 seconds after the first review, beyond the inference timeout.
                    self.assertIn('read log', message)
                else:
                    self.assertIsNone(message)
                self.assertIsNone(event('context'))
            self.assertEqual([t for t, _ in reviews], [900, 1800, 2700, 3600])
            for _, request in reviews:
                self.assertEqual(request['worker'], 'lead')
                self.assertEqual(request['assignment'], run.assignment)
                self.assertIn('missing fixture', str(request['trajectory']))
            first, last = reviews[0][1]['trajectory'], reviews[-1][1]['trajectory']
            self.assertIn('finished stage 1', str(reviews[0][1]['evidence']))
            for evidence in ('check stage 0', 'check stage 2'):
                self.assertIn(evidence, str(first))
            self.assertEqual(last['started'], 10)
            self.assertEqual(last['completed'], 9)
            self.assertEqual(last['repeated'], 9)
            self.assertEqual(last['observations'], 10)
            self.assertEqual(last['failures'], 10)
            self.assertLessEqual(len(last['specialists']), 8)
            self.assertNotIn('check stage 0', str(last))
            self.assertIn('delivered=1', run.activity())

    async def test_assignment_advice_during_delegation(self):
        for change in ('unrelated', 'retry', 'read', 'replace', 'cancel'):
            with self.subTest(change=change):
                reviewed = asyncio.Event()

                async def review(request):
                    if request['worker'] == 'lead':
                        reviewed.set()
                        return NUDGE if not request['prior'] else None

                run = Run('audit', .005, 45, review)
                self.addAsyncCleanup(run.close)
                bridge = Workers(run, 'pi', 'lead')
                lead = run.start('lead', 'audit')
                lead.wait('subagent:batch')
                child = run.start('child', 'check')
                child.observe('check', 'parser', 'broken')
                bridge.pi(dict(session='lead', name='wait', reason='ui'))
                await asyncio.sleep(.02)
                self.assertFalse(reviewed.is_set())
                bridge.pi(dict(session='lead', name='resume', reason='ui'))
                await asyncio.wait_for(reviewed.wait(), 1)
                first = lead.pending
                self.assertIsNotNone(first)
                reviewed.clear()
                child.observe('check', 'other', 'ok')
                await asyncio.wait_for(reviewed.wait(), 1)
                self.assertIs(lead.pending, first)
                if change == 'retry':
                    child.observe('check', 'parser', 'fixed')
                elif change == 'read':
                    child.observe('read', {'path': 'log'}, 'ok')
                elif change == 'replace':
                    run.start('child', 'new')
                run.stop('child', cancel=change == 'cancel')
                self.assertIsNone(lead.take())
                lead.wait('subagent:batch', False)
                self.assertEqual(bool(lead.take()), change == 'unrelated')
                self.assertIsNone(lead.take())
                await run.close()

    async def test_activity_is_coalesced_and_content_free(self):
        check = mock.AsyncMock(side_effect=[None, ValueError('sensitive'), NUDGE])
        run = Run('sensitive', .005, 1, check)
        self.addAsyncCleanup(run.close)
        run.lead = 'sensitive'
        worker = run.start(run.lead, run.assignment)
        for n in range(3):
            worker.observe('sensitive', 'sensitive', n)
            async with asyncio.timeout(1):
                while check.await_count <= n:
                    await asyncio.sleep(.001)
        worker.observe('sensitive', 'sensitive', 'changed')
        self.assertIsNone(worker.take())
        status = run.activity()
        for counter in ('lead=3', 'no_intervention=1', 'failed=1', 'queued=1', 'discarded=1'):
            self.assertIn(counter, status)
        self.assertNotIn('sensitive', run.notice + status)
        self.assertNotIn(NUDGE['action'], status)
        self.assertIsNone(run.activity())

    async def test_overlapping_pi_delegations_keep_child_registration_open(self):
        run = Run('investigate', 60, 1, mock.AsyncMock())
        self.addAsyncCleanup(run.close)
        bridge = Workers(run, 'pi', 'lead')
        bridge.pi(dict(name='start', session='lead', prompt='investigate'))
        for call in ('first', 'second'):
            bridge.pi(dict(name='wait', session='lead', reason='subagent:' + call))
        bridge.pi(dict(name='resume', session='lead', reason='subagent:first'))
        bridge.pi(dict(name='start', session='child', prompt='Task: check'))
        self.assertEqual(run.workers['child'].task, 'Task: check')
        self.assertTrue(run.workers['lead'].waits)
        bridge.pi(dict(name='resume', session='lead', reason='subagent:second'))
        self.assertFalse(run.workers['lead'].waits)
        self.assertIsNone(run.notice)

    async def test_codex_approval_and_scoped_interrupt(self):
        run = Run('audit', 60, 1, mock.AsyncMock())
        self.addAsyncCleanup(run.close)
        bridge = Workers(run, 'codex', 'lead')

        def event(name, key=None, turn='now', **fields):
            return bridge.handle(dict(hook_event_name=name, agent_id=key, session_id='lead',
                                      turn_id=turn, **fields))

        event('UserPromptSubmit')
        event('SubagentStart', 'child')
        event('UserPromptSubmit', 'child', prompt='Review only')
        event('PermissionRequest', 'child', tool_name='Bash')
        event('PostToolUse', 'child', tool_name='Bash', tool_use_id='other')
        self.assertTrue(run.workers['child'].waits)
        event('PreModelRequest', 'child')
        self.assertFalse(run.workers['child'].waits)
        event('Interrupt', 'child', 'old')
        self.assertIn('child', run.workers)
        event('Interrupt', 'child')
        self.assertEqual(list(run.workers), ['lead'])

    async def test_codex_concurrent_handoffs_require_verified_child_scope(self):
        requests = {}
        lead_reviews = []
        ready = asyncio.Event()

        async def review(request):
            if request['worker'] == 'lead':
                lead_reviews.append(request)
                return
            requests[request['worker']] = request['task']
            ready.set()

        run = Run('implement and review', .01, 1, review)
        self.addAsyncCleanup(run.close)
        bridge = Workers(run, 'codex', 'lead')

        def event(name, child=None, **kw):
            return bridge.handle(dict(session_id='lead', hook_event_name=name, turn_id='now',
                                      agent_id=child, agent_type='default', **kw))

        def spawn(label, message, tool='collaborationspawn_agent'):
            event('PostToolUse', tool_name=tool, tool_input=dict(task_name=label, message=message),
                  tool_response=json.dumps(dict(task_name='/root/' + label)))

        event('UserPromptSubmit')
        with tempfile.TemporaryDirectory() as directory:
            def start(child, label, identity=None):
                path = Path(directory, child)
                header = dict(type='session_meta', payload=dict(id=identity or child, session_id='lead',
                                                                agent_path='/root/' + label))
                path.write_text(json.dumps(header) + '\nnot transcript evidence')
                if os.name == 'nt':
                    # Elevated runners can create files owned by Administrators, not the user.
                    from system2_compiler.monitoring.windows import sid_string, user_sid
                    subprocess.run(['icacls', path, '/setowner', '*' + sid_string(user_sid())],
                                   check=True, capture_output=True)
                for name in ('SubagentStart', 'PreModelRequest'):
                    event(name, child, transcript_path=str(path))
                event('PostToolUse', child, tool_name='Bash', tool_response=f'observed {child}')

            editor = 's2_edit_parser__no_release'
            spawn(editor, 'opaque payload')
            start('audit', 'review')
            start('wrong', editor, identity='edit')
            start('edit', editor)
            start('unknown', 'other')
            spawn('other', 'opaque payload')
            await asyncio.wait_for(ready.wait(), 1)
            ready.clear()
            self.assertEqual(requests, {'edit': 'edit parser; no release'})
            spawn('review', 'System2 scope: Review diff; no edits\nPrivate instructions', 'spawn_agent')
            await asyncio.wait_for(ready.wait(), 1)
            self.assertEqual(requests, {'edit': 'edit parser; no release', 'audit': 'Review diff; no edits'})
            event('UserPromptSubmit', 'audit', prompt='Check tests only')
            spawn('review', 'System2 scope: old scope')
            self.assertEqual(run.workers['audit'].task, 'Check tests only')
            for tool in ('collaborationsend_message', 'collaborationfollowup_task', 'wait_agent'):
                event('PostToolUse', tool_name=tool, tool_input=dict(message='opaque'))
            self.assertFalse(run.workers['lead'].history)
            await asyncio.sleep(.03)
            self.assertIn('Review diff; no edits', str(lead_reviews))
            for private in ('Private instructions', 'opaque', 'not transcript evidence', 'observed wrong', 'observed unknown'):
                self.assertNotIn(private, str(lead_reviews))

    async def test_agy_foreground_delegation(self):
        reviews = asyncio.Queue()

        async def review(request):
            if request['worker'] == 'lead':
                reviews.put_nowait(request)
                if 'trajectory' in request:
                    return NUDGE

        run = Run('audit', .005, 1, review)
        self.addAsyncCleanup(run.close)
        bridge = Workers(run, 'agy', 'lead')

        def event(name, conversation='lead', **fields):
            return bridge.handle(dict(conversationId=conversation, rootConversationId='lead', hookEventName=name, **fields))

        event('PreInvocation')
        lead = run.workers['lead']
        task = 'verify counts ' + 'context ' * 200 + 'no edits'
        call = dict(name='invoke_subagent', args=dict(Prompt=task, other='private args'))
        event('PreToolUse', toolCall=call)
        self.assertTrue(lead.paused())
        event('PostToolUse', toolCall=call, result='Created the following subagent:\n'
              '{"conversationId":"child","transcript":"private history"}\nWait for result.')
        self.assertFalse(lead.paused())
        request = await asyncio.wait_for(reviews.get(), 1)
        self.assertIn('verify counts', str(request['evidence']))
        self.assertNotIn(task, str(request))
        self.assertNotIn('private', str(request))

        event('PreInvocation', 'child', lastUserInput='')
        self.assertEqual(run.workers['child'].task, task)
        check = dict(name='run_command', args=dict(CommandLine='check'))
        event('PreToolUse', 'child', toolCall=check)
        self.assertTrue(lead.paused())
        event('PostToolUse', 'child', toolCall=check, result='missing fixture')
        self.assertIsNone(event('PreInvocation', 'child', lastUserInput=''))
        request = await asyncio.wait_for(reviews.get(), 1)
        self.assertIn('missing fixture', str(request['trajectory']))
        self.assertIsNotNone(lead.pending)
        self.assertIsNone(lead.take())
        self.assertIsNone(event('PreInvocation', 'child', lastUserInput=''))
        event('Stop', 'child', fullyIdle=False)
        self.assertIn('read log', event('PreInvocation'))
        self.assertIsNone(event('PreInvocation'))

    async def test_agy_delegation_does_not_clear_other_waits(self):
        run = Run('audit', 60, 1, mock.AsyncMock())
        self.addAsyncCleanup(run.close)
        bridge = Workers(run, 'agy', 'lead')

        def event(name, **fields):
            return bridge.handle(dict(conversationId='lead', hookEventName=name, **fields))

        event('PreInvocation')
        lead = run.workers['lead']
        spawn = dict(name='invoke_subagent', args=dict(Prompt='verify counts'))
        pending = dict(name='invoke_subagent', args=dict(Prompt='unconfirmed'))
        for other in (dict(name='run_command', args=dict(CommandLine='check')), pending):
            event('PreToolUse', toolCall=other)
            event('PreToolUse', toolCall=spawn)
            self.assertTrue(lead.paused())
            event('PostToolUse', toolCall=spawn, result='{"conversationId":"child"}')
            self.assertTrue(lead.paused())
            event('PreInvocation')
            self.assertFalse(lead.paused())
        for response in (dict(result='unrecognized response'), dict(error='denied', result='{"conversationId":"x"}')):
            event('PreToolUse', toolCall=pending)
            event('PostToolUse', toolCall=pending, **response)
            self.assertTrue(lead.paused())
            self.assertNotIn('unconfirmed', str(Review(lead).request()))
            self.assertNotIn('x', bridge.handoffs)
            event('PreInvocation')

    async def test_orchestration_advice_at_native_lead_boundary(self):
        for host in COMMAND:
            with self.subTest(host=host):
                ready = asyncio.Event()

                assignment = asyncio.Event()
                requests = []

                async def review(request):
                    if request['worker'] == 'lead':
                        requests.append(request)
                        assignment.set()
                        return None
                    ready.set()
                    return dict(NUDGE, recipient='orchestrator', action='Withdraw registry prerequisite')

                run = Run('warn on all four hosts', .005, 1, review)
                self.addAsyncCleanup(run.close)
                bridge = Workers(run, host, 'lead')
                task = 'build registry; no edits'

                def hook(name, agent=None, **fields):
                    return bridge.handle(dict(session_id='lead', agent_id=agent, hook_event_name=name, **fields))

                if host == 'pi':
                    bridge.pi(dict(session='lead', name='start', prompt=run.assignment))
                    bridge.pi(dict(session='lead', name='wait', reason='subagent:job'))
                    bridge.pi(dict(session='child', name='start', prompt='Task: ' + task))
                elif host == 'agy':
                    bridge.agy(dict(conversationId='lead', hookEventName='PreInvocation'))
                    bridge.agy(dict(conversationId='child', hookEventName='PreInvocation', lastUserInput=task))
                    bridge.agy(dict(conversationId='lead', hookEventName='Stop', fullyIdle=False))
                else:
                    hook('UserPromptSubmit')
                    if host == 'claude':
                        hook('PreToolUse', tool_name='Agent', tool_input=dict(prompt=task, subagent_type='executor'))
                        hook('SubagentStart', 'child', agent_type='executor')
                    else:
                        hook('UserPromptSubmit', 'child', prompt=task)
                        hook('PreToolUse', tool_name='collaborationwait_agent')
                child = run.workers['child']
                child.observe('check', 'registry', 'exit 1')
                await asyncio.wait_for(ready.wait(), 1)
                await asyncio.wait_for(assignment.wait(), 1)
                self.assertEqual(requests[0]['assignment'], 'warn on all four hosts')
                self.assertIn(task, str(requests[0]['trajectory']))
                self.assertIn('registry', str(requests[0]['trajectory']))
                self.assertIsNone(child.take())
                if host == 'pi':
                    bridge.pi(dict(session='child', name='stop'))
                    self.assertIsNone(bridge.pi(dict(session='lead', name='context')))
                    bridge.pi(dict(session='lead', name='resume', reason='subagent:job'))
                    message = bridge.pi(dict(session='lead', name='context'))
                elif host == 'agy':
                    bridge.agy(dict(conversationId='child', hookEventName='Stop'))
                    message = bridge.agy(dict(conversationId='lead', hookEventName='PreInvocation'))
                else:
                    hook('SubagentStop', 'child')
                    if host == 'claude':
                        response = dict(content=[dict(type='text', text='check failed'),
                                                 dict(type='other', value='not evidence')], transcript='private')
                        self.assertIsNone(hook('PostToolUse', tool_name='Agent', tool_input=dict(prompt=task),
                                               tool_response=response))
                        result = run.workers['lead'].history[-1][0]
                        self.assertEqual((result['input'], json.loads(result['outcome'])), (task, ['check failed']))
                        message = hook('PostToolBatch')
                    else:
                        message = hook('PostToolUse', tool_name='collaborationwait_agent')
                for value in ('child', task, 'exit 1', 'Withdraw registry prerequisite'):
                    self.assertIn(value, message)
                self.assertIsNone(run.workers['lead'].take())
                await run.close()

    async def test_lead_activity_during_specialist_review(self):
        for recipient in ('orchestrator', 'worker'):
            for activity in ('read', 'changed', 'unrelated'):
                with self.subTest(recipient=recipient, activity=activity):
                    started, release, returned = asyncio.Event(), asyncio.Event(), asyncio.Event()
                    action = 'Read requirements.md before adding the registry'

                    async def review(request):
                        if request['worker'] == 'lead':
                            return None
                        started.set()
                        await release.wait()
                        returned.set()
                        return dict(NUDGE, recipient=recipient, action=action)

                    run = Run('audit', .005, 1, review)
                    self.addAsyncCleanup(run.close)
                    run.lead = 'lead'
                    lead = run.start('lead', 'audit')
                    child = run.start('child', 'check registry')
                    child.observe('check', 'registry', 'missing')
                    await asyncio.wait_for(started.wait(), 1)
                    if activity == 'read':
                        lead.observe('Read', {'file_path': 'requirements.md'}, 'ok')
                    elif activity == 'changed':
                        lead.observe('check', 'registry', 'present')
                    else:
                        lead.observe('check', 'registry', 'missing')
                        lead.observe('Read', {'file_path': 'other.md'}, 'ok')
                    # The relevant observation must survive history rollover.
                    for i in range(8):
                        lead.observe('check', str(i), 'ok')
                    release.set()
                    await asyncio.wait_for(returned.wait(), 1)
                    self.assertEqual(bool(child.take()), recipient == 'worker')
                    self.assertEqual(bool(lead.take()), recipient == 'orchestrator' and activity == 'unrelated')
                    await run.close()

    async def test_sibling_activity_only_supersedes_matching_routed_advice(self):
        for queued in (False, True):
            for activity in ('retry', 'read', 'unrelated', 'unscoped', 'worker'):
                with self.subTest(queued=queued, activity=activity):
                    ready = asyncio.Event()

                    def observe():
                        sibling = run.start('B', None if activity == 'unscoped' else 'verify')
                        if activity == 'read':
                            sibling.observe('read_file', {'path': 'log'}, 'ok', failed=False)
                        else:
                            command = 'other' if activity == 'unrelated' else 'check'
                            sibling.observe('exec_command', {'cmd': command}, 'ok', failed=False)
                        run.stop('B')

                    async def review(request):
                        if request['worker'] != 'A':
                            return None
                        if not queued:
                            observe()
                        ready.set()
                        return NUDGE if activity == 'worker' else dict(NUDGE, recipient='orchestrator')

                    run = Run('audit', .005, 1, review)
                    self.addAsyncCleanup(run.close)
                    run.lead = 'lead'
                    lead = run.start('lead', 'audit')
                    child = run.start('A', 'check')
                    child.observe('exec_command', {'cmd': 'check'}, 'exit 1', failed=True)
                    await asyncio.wait_for(ready.wait(), 1)
                    if queued:
                        if activity != 'worker':
                            run.stop('A')
                        observe()
                    self.assertEqual(bool(child.take()), activity == 'worker')
                    self.assertEqual(bool(lead.take()), activity in ('unrelated', 'unscoped'))
                    self.assertEqual(run.counts['discarded'], int(activity in ('retry', 'read')))
                    await run.close()

    async def test_routed_advice_lifetime_and_deduplication(self):
        for case in ('retry', 'lead-read', 'replace-child', 'replace-run', 'cancel', 'complete',
                     'delayed', 'duplicate', 'self'):
            with self.subTest(case=case):
                ready = asyncio.Event()

                async def review(request):
                    if request['worker'] == 'lead' and case != 'self':
                        return None
                    ready.set()
                    return dict(NUDGE, recipient='orchestrator')

                run = Run('audit', .005, 1, review)
                self.addAsyncCleanup(run.close)
                bridge = Workers(run, 'claude', 'lead')
                lead = run.start('lead', 'audit')
                source = lead if case == 'self' else run.start('child', 'check')
                source.observe('check', 'A', 1)
                await asyncio.wait_for(ready.wait(), 1)
                self.assertIsNone(bridge.handle(dict(session_id='other', hook_event_name='PreToolUse')))
                if case == 'retry':
                    source.observe('check', 'A', 0)
                elif case == 'lead-read':
                    run.stop('child')
                    lead.observe('Read', {'file_path': 'log'}, 'ok')
                elif case == 'replace-child':
                    run.start('child', 'different')
                elif case == 'replace-run':
                    lead = run.start('lead', 'other')
                elif case == 'cancel':
                    bridge.handle(dict(session_id='lead', hook_event_name='Interrupt', agent_id='child'))
                elif case == 'complete':
                    await run.close()
                elif case == 'delayed':
                    run.stop('child')
                    with mock.patch('time.monotonic', return_value=time.monotonic() + 600):
                        self.assertIn('read log', lead.take())
                elif case == 'duplicate':
                    ready.clear()
                    run.start('second', 'another check').observe('check', 'B', 1)
                    await asyncio.wait_for(ready.wait(), 1)
                lead.wait('approval')
                self.assertIsNone(lead.take())
                lead.wait('approval', False)
                result = lead.take()
                if case in ('self', 'duplicate'):
                    self.assertEqual(result.count('read log'), 1)
                else:
                    self.assertIsNone(result)
                self.assertIsNone(lead.take())
                await run.close()

    async def test_interval_no_overlap_no_repeat_and_dedupe(self):
        started, release = asyncio.Event(), asyncio.Event()
        calls = []

        async def check(request):
            calls.append(request)
            started.set()
            await release.wait()
            return NUDGE

        run = Run('audit', .01, 1, check)
        self.addAsyncCleanup(run.close)
        w = run.start('one', 'A')
        w.observe('check', 'A', 1)
        self.assertFalse(calls)
        await asyncio.wait_for(started.wait(), 1)
        w.observe('read', 'file', 'log')
        await asyncio.sleep(.04)
        self.assertEqual(len(calls), 1)
        release.set()
        await asyncio.sleep(.005)
        self.assertIn('read log', w.take())
        await asyncio.sleep(.05)
        self.assertEqual(len(calls), 2)
        self.assertIsNone(w.take())
        self.assertEqual(calls[1]['prior'], [NUDGE])

    async def test_isolation_pause_replacement_and_stop(self):
        check = mock.AsyncMock(return_value=NUDGE)
        run = Run('audit', .005, 1, check)
        self.addAsyncCleanup(run.close)
        hook = Workers(run, 'claude', 'mine')

        def event(name, session='mine', **fields):
            return hook.handle(dict(session_id=session, hook_event_name=name, **fields))

        event('UserPromptSubmit', prompt='A')
        event('PreToolUse', tool_name='Agent', tool_input={'subagent_type': 'system2:executor', 'prompt': 'fix A'})
        event('SubagentStart', agent_id='child', agent_type='system2:executor')
        event('PostToolUse', agent_id='child', tool_name='Bash', tool_response='failed')
        event('PermissionRequest', agent_id='child', tool_name='Edit')
        await asyncio.sleep(.03)
        check.assert_not_called()
        # A denial produces no PostToolUseFailure. A parallel completion isn't a resolution.
        event('PostToolUse', agent_id='child', tool_name='Edit', tool_use_id='other', tool_response='ok')
        await asyncio.sleep(.03)
        check.assert_not_called()
        event('PostToolBatch', agent_id='child', tool_calls=[
            dict(tool_name='Edit', tool_use_id='denied'), dict(tool_name='Edit', tool_use_id='other')])
        await asyncio.sleep(.03)
        self.assertIn('fix A', [call.args[0]['task'] for call in check.call_args_list])
        self.assertFalse(event('PreToolUse', session='other', agent_id='child', tool_name='Read'))
        self.assertFalse(event('PreToolUse', tool_name='Read'))
        self.assertIsNotNone(run.workers['child'].pending)
        event('SubagentStop', agent_id='child')
        event('SubagentStart', agent_id='child', agent_type='other')
        self.assertFalse(event('PreToolUse', agent_id='child', tool_name='Read'))
        event('Interrupt')
        self.assertFalse(run.workers)

    async def test_claude_elicitation_pauses_until_batch_resolves(self):
        self.assertTrue({'Elicitation', 'PostToolBatch'} <= json.loads((ROOT / "plugin/hooks/hooks.json").read_text())['hooks'].keys())
        check = mock.AsyncMock(return_value=NUDGE)
        run = Run('audit', .005, 1, check)
        self.addAsyncCleanup(run.close)
        hook = Workers(run, 'claude', 'mine')

        def event(name, **fields):
            return hook.handle(dict(session_id='mine', hook_event_name=name, **fields))

        event('UserPromptSubmit', prompt='audit')
        self.assertFalse(event('Elicitation', mcp_server_name='example', message='input?'))
        event('PostToolUse', tool_name='Read', tool_response='ok')
        await asyncio.sleep(.03)
        check.assert_not_called()
        event('PostToolBatch', tool_calls=[])
        await asyncio.sleep(.03)
        check.assert_awaited_once()

    async def test_pi_read_during_review_supersedes_only_matching_advice(self):
        for path, action, queued, deliver in (
                (r'C:\work\receipt.txt', 'Read receipt.txt next.', False, False),
                ('/tmp/receipt.txt', 'Read `receipt.txt` next.', False, False),
                ('/tmp/receipt.txt', 'Read `receipt.txt` next.', True, False),
                ('/tmp/other-receipt.txt', 'Read `receipt.txt` next.', False, True),
                ('/tmp/receipt.txt', 'Read actual.txt and compare with receipt.txt.', False, True),
                ('/tmp/receipt.txt', 'Read actual.txt and compare with receipt.txt.', True, True)):
            with self.subTest(path=path, action=action, queued=queued):
                ready = asyncio.Event()

                def event(name, **fields):
                    return hook.handle(dict(session='mine', name=name, **fields))

                def reads():
                    for target in [path] + [f'unrelated-{i}' for i in range(8)]:
                        event('tool', tool='read', args={'path': target}, result={'error': False, 'text': ['ok']})

                async def check(request):
                    if not queued:
                        reads()
                    ready.set()
                    return dict(NUDGE, action=action)

                run = Run('audit', .005, 1, check)
                self.addAsyncCleanup(run.close)
                hook = Workers(run, 'pi', 'mine')
                event('start', prompt='audit')
                event('tool', tool='read', args={'path': 'trial.txt'}, result={'error': True})
                await asyncio.wait_for(ready.wait(), 1)
                if queued:
                    reads()
                self.assertEqual(len(run.workers['mine'].history), 8)
                advice = event('context')
                await run.close()
                self.assertEqual(bool(advice), deliver)

    async def test_same_status_changed_content_supersedes_advice(self):
        for queued in (False, True):
            for tool, failed, before, after, deliver in (
                    ('read', False, 'enabled=false', 'enabled=true', False),
                    ('read', False, 'enabled=false', 'enabled=false', True),
                    ('read', False, 'x' * 700 + 'off' + 'x' * 700, 'x' * 700 + 'on' + 'x' * 700, False),
                    ('bash', True, 'missing file', 'permission denied', False)):
                with self.subTest(queued=queued, tool=tool, after=after):
                    ready = asyncio.Event()

                    async def review(request):
                        # A coarse clock can fire another tick before the test resumes.
                        # Only the original review should propose a change.
                        if ready.is_set():
                            return None
                        if not queued:
                            observe(after)
                        ready.set()
                        return dict(NUDGE, action='Set enabled=true')

                    run = Run('configure', .005, 1, review)
                    self.addAsyncCleanup(run.close)
                    bridge = Workers(run, 'pi', 'lead')
                    bridge.pi(dict(session='lead', name='start', prompt='configure'))

                    def observe(text):
                        bridge.pi(dict(session='lead', name='tool', tool=tool, args={'path': 'config.json'},
                                       result=dict(error=failed, text=[text])))

                    observe(before)
                    await asyncio.wait_for(ready.wait(), 1)
                    if queued:
                        observe(after)
                    self.assertEqual(bool(bridge.pi(dict(session='lead', name='context'))), deliver)
                    await run.close()

    async def test_pi_retry_and_history_rollover(self):
        for retry, reads, deliver in ((True, 0, True), (None, 10, True), (False, 10, False)):
            with self.subTest(retry=retry, reads=reads):
                ready = asyncio.Event()

                async def review(request):
                    ready.set()
                    return NUDGE

                run = Run('test', .005, 1, review)
                self.addAsyncCleanup(run.close)
                hook = Workers(run, 'pi', 'mine')
                hook.handle(dict(session='mine', name='start', prompt='test'))
                check = dict(session='mine', name='tool', tool='bash', args={'command': 'make test'})
                hook.handle(dict(check, result=dict(error=True, text=['FAILED in 0.12s'])))
                await asyncio.wait_for(ready.wait(), 1)
                if retry is not None:
                    output = 'FAILED in 0.13s' if retry else 'PASS'
                    hook.handle(dict(check, result=dict(error=retry, text=[output])))
                for i in range(reads):
                    hook.handle(dict(session='mine', name='tool', tool='read', args={'path': str(i)},
                                           result=dict(error=False, text=['ok'])))
                self.assertEqual(bool(hook.handle(dict(session='mine', name='context'))), deliver)
                await run.close()

    async def test_obsolete_outcome_disable_and_cancellation(self):
        check = mock.AsyncMock(return_value=NUDGE)
        run = Run('test', .005, 1, check)
        w = run.start('child', 'A')
        w.observe('check', 'A', 1)
        await asyncio.sleep(.02)
        w.observe('check', 'A', 0)
        self.assertIsNone(w.take())
        await run.close()
        self.assertIsNone(run.start('new', 'B'))
        await run.close()
        self.assertTrue(w.loop.cancelled())

    @skipUnless(os.name == 'posix', 'POSIX process groups')
    async def test_timeout_kills_process_group(self):
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / 'child'
            async def hang(request):
                script = ('import os,time,pathlib; pathlib.Path("child").write_text(str(os.getpid())); '
                          'time.sleep(10)')
                await execute([sys.executable, '-ISB', '-c', script], directory)
            run = Run('test', .01, .3, hang)
            w = run.start('worker', 'job')
            w.observe('check', 'job', 1)
            await asyncio.sleep(.5)
            self.assertIn('timed out', run.notice)
            self.assertIsNone(w.take())
            with self.assertRaises(ProcessLookupError):
                os.kill(int(marker.read_text()), 0)
            await run.close()

    async def test_contract_default_model_and_recursion(self):
        self.assertIsNone(parse('{"status":"no_intervention"}'))
        for recipient in ('worker', 'orchestrator'):
            advice = dict(NUDGE, recipient=recipient)
            self.assertEqual(parse(json.dumps(dict(advice, status='advice'))), advice)
        for invalid in ('failed', '{}', '{"status":"advice","action":"edit"}',
                        '{"status":"advice","evidence":"x","problem":"y","action":"z"}',
                        json.dumps(dict(NUDGE, status='advice', recipient='some-session'))):
            with self.assertRaises(ValueError):
                parse(invalid)
        with mock.patch('system2_compiler.monitoring.monitors.execute', return_value='{"status":"no_intervention"}') as cli:
            await review('pi', None, {})
            self.assertNotIn('--model', cli.call_args.args[0])
        with mock.patch.dict(os.environ, S2_META_REVIEW='1'):
            self.assertEqual(handle('pi', {}), {})


class Activation(TestCase):
    @skipUnless(os.name == 'posix', 'POSIX signal handling')
    def test_launcher_kills_stalled_probe_and_uses_next_python(self):
        launcher = ROOT / 'compiler/system2_compiler/monitoring/launcher.cjs'
        with tempfile.TemporaryDirectory() as tmp:
            first, second = Path(tmp, 'first'), Path(tmp, 'second')
            first.mkdir()
            second.mkdir()
            shim = first / 'python3'
            # Outlast the discovery budget, but self-terminate even on regression.
            shim.write_text("#!/bin/sh\ntrap '' TERM\necho $$ > probe.pid\nexec /bin/sleep 4\n")
            shim.chmod(0o700)
            (second / 'python3').symlink_to(sys.executable)
            event = dict(session_id=uuid.uuid4().hex, hook_event_name='UserPromptSubmit',
                         prompt='/system2:run --monitor invalid task')
            result = subprocess.run([shutil.which('node'), launcher, 'claude'], cwd=tmp,
                                    env=dict(os.environ, PATH=f'{first}{os.pathsep}{second}'),
                                    input=json.dumps(event), text=True, capture_output=True, check=True, timeout=8)
            self.assertIn('Expected --monitor', json.loads(result.stdout)['systemMessage'])
            with self.assertRaises(ProcessLookupError):
                os.kill(int(Path(tmp, 'probe.pid').read_text()), 0)

    def test_unmonitored_hooks_stay_quiet_if_private_directory_is_unusable(self):
        event = dict(session_id='lead', hook_event_name='UserPromptSubmit')
        with mock.patch('system2_compiler.monitoring.hook.endpoint', side_effect=PermissionError):
            self.assertEqual(handle('claude', dict(event, prompt='/system2:run task')), {})
            reply = handle('claude', dict(event, prompt='/system2:run --monitor pi task'))
            self.assertIn('unavailable', reply['systemMessage'])

    @skipUnless(os.name == 'posix', 'POSIX host liveness')
    def test_idle_owner_detection(self):
        self.assertTrue(owner_alive(os.getpid()))
        with mock.patch('os.kill', side_effect=ProcessLookupError):
            self.assertFalse(owner_alive(os.getpid()))

    def test_only_explicit_initial_monitor_options(self):
        for worker, command in COMMAND.items():
            for text in ['ordinary chat', f'please {command} --monitor pi task',
                         f'{command} -- --monitor pi task', f'{command} test --monitor pi',
                         f'{command} "--monitor" pi literal']:
                self.assertIsNone(options(worker, text))
            defaults = options(worker, command + ' --monitor pi task')
            self.assertEqual((defaults['interval'], defaults['timeout']), (900, 45))
            prompt = command + ' --no-default --monitor pi --monitor-model test/id --interval 8 --monitor-timeout 3'
            self.assertEqual(options(worker, prompt + ' -- foo\n --interval 4'), {
                'host': 'pi', 'model': 'test/id', 'interval': 8, 'timeout': 3, 'assignment': 'foo\n --interval 4'})
            for suffix in ['bad task', 'pi', 'pi --monitor-model x x', 'pi --interval nan x',
                           'pi --interval -1 x', 'pi --monitor-timeout inf x',
                           'pi --monitor codex x', 'pi --interval 2 --interval 3 x', 'pi --']:
                with self.assertRaises(ValueError):
                    options(worker, command + ' --monitor ' + suffix)


FAKE = """#!/usr/bin/env python3
import json, sys, os
from pathlib import Path

name = Path(sys.argv[0]).name
if 'mcp' in sys.argv:
    print('[]')
    sys.exit()
assert os.environ['S2_META_REVIEW'] == '1'
assert '--model' not in sys.argv
assert {'claude':'--safe-mode','pi':'--no-tools','codex':'--no-subagents','agy':'--agent'}[name] in sys.argv
text = sys.stdin.read()
if name == 'agy':
    text = json.loads(text)['message']['content']
payload = json.loads(text.splitlines()[-1])
if payload['worker'] == 'child':
    Path(os.environ['CAPTURE']).write_text(json.dumps([name, payload]))
    reply = json.dumps(dict(status='advice', recipient='worker', evidence='failed', problem='not checked', action='inspect counts'))
else:
    reply = json.dumps(dict(status='no_intervention'))
if name == 'agy':
    reply = json.dumps(dict(result=dict(status='SUCCESS',response=reply)))
print(reply)
"""


@skipUnless(os.name == 'posix', 'Native monitor requires Unix sockets')
class PackagedRoutes(TestCase):
    def test_all_routes(self):
        # Execute the packaged worker bridge, real IPC and scheduling, with native event
        # fixtures. Only the four external review CLIs are replaced.
        with tempfile.TemporaryDirectory() as directory:
            for host in COMMAND:
                tool = Path(directory, host)
                tool.write_text(FAKE)
                tool.chmod(0o700)
            for worker in COMMAND:
                for monitor in COMMAND:
                    with self.subTest(worker=worker, monitor=monitor):
                        self.route(worker, monitor, directory)

    def test_agy_owner_survives_hook_shell_with_and_without_node(self):
        folder = ROOT / 'distributions/antigravity'
        command = json.loads((folder / 'hooks.json').read_text())['system2-monitor']['PreInvocation'][0]['command']
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, 'python3').symlink_to(sys.executable)
            for path in (os.environ['PATH'], directory):
                with self.subTest(node=path != directory):
                    root = uuid.uuid4().hex
                    event = dict(conversationId=root, hookEventName='PreInvocation',
                                 lastUserInput='/system2 --monitor pi check')
                    result = subprocess.run(['/bin/sh', '-c', command], env=dict(os.environ, PATH=path),
                                            input=json.dumps(event), cwd=folder, text=True,
                                            capture_output=True, check=True, timeout=5)
                    try:
                        notice = json.loads(result.stdout)['injectSteps'][0]['systemMessage']['systemMessage']
                        pid = notice.split('kill -USR1 ')[1].rstrip('.')
                        args = subprocess.check_output(['ps', '-ww', '-p', pid, '-o', 'args='], text=True)
                        self.assertEqual(args.split()[-1], str(os.getpid()))
                    finally:
                        handle('agy', dict(conversationId=root, hookEventName='Stop', fullyIdle=True))
                    self.assert_closed(Path(endpoint('agy', root)))

    def test_agy_lead_stops_before_child_registers(self):
        with tempfile.TemporaryDirectory() as directory:
            tool = Path(directory, 'pi')
            tool.write_text(FAKE)
            tool.chmod(0o700)
            self.route('agy', 'pi', directory, stop_first=True)

    def test_agy_terminal_stop_discards_pending_handoff(self):
        for idle, reason in [(True, 'NO_TOOL_CALL'), (False, 'USER_CANCELED'), (False, 'ERROR')]:
            with self.subTest(idle=idle, reason=reason):
                root = uuid.uuid4().hex
                handle('agy', dict(conversationId=root, hookEventName='PreInvocation',
                                   lastUserInput='/system2 --monitor pi audit'))
                path = Path(endpoint('agy', root))
                self.assertTrue(path.exists())
                handle('agy', dict(conversationId=root, hookEventName='PostToolUse',
                                   toolCall=dict(name='invoke_subagent', args=dict(Prompt='verify counts')),
                                   result='{"conversationId": "child"}'))
                handle('agy', dict(conversationId=root, hookEventName='Stop',
                                   fullyIdle=idle, terminationReason=reason))
                self.assert_closed(path)

    def route(self, worker, monitor, directory, *, stop_first=False):
        root = str(os.getpid()) if worker == 'pi' else uuid.uuid4().hex
        capture = Path(directory, root)
        env = dict(os.environ, CAPTURE=str(capture), PATH=directory + os.pathsep + os.environ['PATH'])
        env.pop('S2_META_REVIEW', None)
        folder = ROOT / 'distributions' / ('antigravity' if worker == 'agy' else worker) / 'compiler'
        if worker == 'claude':
            folder = ROOT / 'plugin/scripts/_system2_compiler'
        script = folder / 'system2_compiler/monitoring/launcher.cjs'
        if worker == 'pi':
            command = ['node', '-e', 'const {request} = require(process.argv[1]);'
                       'request("pi",require("fs").readFileSync(0,"utf8")).then(r=>console.log(JSON.stringify(r)))',
                       str(script)]
        elif worker == 'agy':
            manifest = json.loads((folder.parent / 'hooks.json').read_text())
            command = ['/bin/sh', '-c', manifest['system2-monitor']['PreInvocation'][0]['command']]
        else:
            package = ROOT / 'plugin' if worker == 'claude' else folder.parent
            manifest = json.loads((package / 'hooks/hooks.json').read_text())
            env.update(CLAUDE_PLUGIN_ROOT=str(package), PLUGIN_ROOT=str(package))
            command = ['/bin/sh', '-c', manifest['hooks']['UserPromptSubmit'][0]['hooks'][0]['command']]

        def emit(**fields):
            result = subprocess.run(command,
                                    input=json.dumps(fields), text=True, capture_output=True, check=True,
                                    cwd=folder.parent if worker == 'agy' else directory, timeout=6, env=env)
            self.assertFalse(result.stderr)
            return json.loads(result.stdout)

        def start(prompt):
            if worker == 'pi':
                return emit(leadPid=root, session=root, name='start', prompt=prompt)
            if worker == 'agy':
                return emit(conversationId=root, hookEventName='PreInvocation', lastUserInput=prompt)
            return emit(session_id=root, hook_event_name='UserPromptSubmit', prompt=prompt)

        def child(name, **kwargs):
            if worker == 'pi':
                return emit(leadPid=root, session='child', child=True, name=name, **kwargs)
            if worker == 'agy':
                return emit(conversationId='child', rootConversationId=root, hookEventName=name, **kwargs)
            return emit(session_id=root, agent_id='child', hook_event_name=name, turn_id='active', **kwargs)

        self.assertFalse(start(COMMAND[worker] + ' ordinary task'))
        prompt = COMMAND[worker] + f' --monitor {monitor} --interval 0.03 audit; no edits'
        self.assertIn('monitoring active', str(start(prompt)))
        try:
            if worker == 'pi':
                emit(leadPid=root, session=root, name='wait', reason='subagent:job')
                child('start', prompt='Task: verify counts')
                child('tool', tool='bash', args={'command': 'check'}, result={'error': True, 'text': ['failed']})
            elif worker == 'agy':
                emit(conversationId=root, hookEventName='PostToolUse',
                     toolCall=dict(name='invoke_subagent', args=dict(Prompt='verify counts')),
                     result='Created the following subagent:\n{"conversationId": "child"}\nWait for result.')
                if not stop_first:
                    child('PreInvocation', lastUserInput='')
                emit(conversationId=root, hookEventName='Stop', fullyIdle=False, terminationReason='NO_TOOL_CALL')
                if stop_first:
                    child('PreInvocation', lastUserInput='')
                child('PostToolUse', toolCall={'name': 'run_command', 'args': 'check'}, result='failed')
                child('PreInvocation', lastUserInput='')
            elif worker == 'codex':
                label = 's2_verify_counts__no_edits'
                meta = Path(directory, root + '.jsonl')
                meta.write_text(json.dumps(dict(type='session_meta', payload=dict(
                    session_id=root, id='child', agent_path='/root/' + label))))
                child('SubagentStart', agent_type='default', transcript_path=str(meta))
                emit(session_id=root, hook_event_name='PostToolUse', tool_name='collaborationspawn_agent',
                     tool_input=dict(task_name=label, message='opaque'),
                     tool_response=json.dumps(dict(task_name='/root/' + label)))
                child('PostToolUse', tool_name='Bash', tool_input={'command': 'check'},
                      tool_response={'exit_code': 1, 'stdout': 'failed'})
            else:
                child('SubagentStart', agent_type='test-engineer')
                child('PostToolUse', tool_name='Bash', tool_input={'command': 'check'}, tool_response='failed')
            deadline = time.monotonic() + 4
            while time.monotonic() < deadline:
                if worker == 'pi':
                    result = child('context')
                elif worker == 'agy':
                    result = child('PreInvocation', lastUserInput='')
                else:
                    result = child('PreToolUse', tool_name='Read')
                if result:
                    break
                time.sleep(.02)
            self.assertIn('inspect counts', str(result))
            name, request = json.loads(capture.read_text())
            self.assertEqual((monitor, 'child', 'audit; no edits'), (name, request['worker'], request['assignment']))
            self.assertIn('failed', str(request['evidence']))
            if worker == 'agy':
                self.assertEqual(request['task'], 'verify counts')
            if worker == 'codex':
                self.assertEqual(request['task'], 'verify counts; no edits')
                self.assertNotIn('opaque', str(request))
        finally:
            if worker == 'pi':
                emit(leadPid=root, session=root, name='stop')
            elif worker == 'agy':
                child('Stop', fullyIdle=True, terminationReason='NO_TOOL_CALL')
            else:
                child('SubagentStop')
                emit(session_id=root, hook_event_name='Stop')
        self.assert_closed(Path(endpoint(worker, root)))

    def assert_closed(self, path):
        end = time.monotonic() + 2
        while path.exists() and time.monotonic() < end:
            time.sleep(.02)
        self.assertFalse(path.exists())
