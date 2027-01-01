"""One in-memory review loop per active assignment. All events run on one asyncio loop."""

import asyncio
from collections import deque
import json
import re
import time
import uuid


def excerpt(value, limit=1200):
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    if len(text) <= limit:
        return text
    return text[:limit // 2] + ' … ' + text[-limit // 2:]


def result_key(tool, outcome, failed):
    """Keep a local fingerprint even when the middle of a long result is elided."""
    command = tool in ('bash', 'Bash', 'run_command', 'exec_command')
    if command and isinstance(outcome, dict):
        outcome = {k: v for k, v in outcome.items() if k not in ('duration_ms', 'wall_time_seconds')}
    if not isinstance(outcome, str):
        outcome = json.dumps(outcome, ensure_ascii=False, sort_keys=True)
    if command:
        outcome = re.sub(r'\b((?:FAILED|ERROR|passed|failed|errors?) in )\d+(?:\.\d+)?s\b',
                         r'\1<duration>', outcome)
    return failed, hash(outcome)


def recommends_read(action, path):
    # Match the object of a read, not a file mentioned later as a comparison.
    verb = r'''(?i:\b(?:read|open|inspect|view)\s+(?:the )?(?:file )?(?:on )?)['"`]?(?:\./)?'''
    basename = path.replace('\\', '/').rsplit('/', 1)[-1]
    target = rf"({re.escape(path)}|{re.escape(basename)})"
    return re.search(verb + target + r'(?![\w/-]|\.\w)', action)


class Worker:
    def __init__(self, run, key, task):
        self.run, self.key, self.task = run, key, task
        self.history = deque(maxlen=8)
        self.review_outcomes = {}
        self.review_reads = None
        self.lead_reads = None
        self.prior = deque(maxlen=3)
        self.pending = None
        self.waits = set()
        self.revision = self.reviewed = 0
        self.loop = asyncio.create_task(self.schedule())

    def observe(self, tool, args, outcome, *, failed=None):
        record = {'tool': tool, 'input': excerpt(args), 'outcome': excerpt(outcome)}
        if failed is not None:
            record['failed'] = failed
        # Remember a changed result even if a later batch evicts it before delivery.
        key = tool, record['input']
        result = result_key(tool, outcome, failed)
        self.check_freshness(key, result, args)
        if self.key == self.run.lead and self.run.workers.get(self.key) is self:
            for source in self.run.workers.values():
                if source is not self and source.lead_reads is not None:
                    source.check_freshness(key, result, args, lead_only=True)
            for source in self.run.routed.values():
                source.check_freshness(key, result, args)
        self.history.append((record, result))
        self.revision += 1

    def check_freshness(self, key, result, args, *, lead_only=False):
        tool, failed = key[0], result[0]
        if self.review_outcomes and key in self.review_outcomes and self.review_outcomes[key] != result:
            if lead_only:
                self.lead_reads = None  # A changed result rules out only lead-directed advice.
            else:
                self.review_outcomes = None
            return
        if not failed and tool in ('read', 'Read', 'view_file', 'read_file') and isinstance(args, dict):
            path = args.get('path') or args.get('file_path') or args.get('AbsolutePath')
            if isinstance(path, str) and path and self.review_outcomes:
                path = excerpt(path, 240)
                if lead_only:
                    self.lead_reads.add(path)
                elif self.review_reads is not None:
                    self.review_reads.add(path)
                elif self.pending and recommends_read(self.pending[1]['action'], path):
                    self.review_outcomes = None

    def wait(self, reason, waiting=True):
        if waiting:
            self.waits.add(reason)
        else:
            self.waits.discard(reason)

    async def schedule(self):
        while True:
            await asyncio.sleep(self.run.interval)
            if self.waits or self.reviewed == self.revision:
                continue
            if self.pending and self.review_outcomes and time.monotonic() - self.pending[0] <= self.run.timeout:
                continue
            self.reviewed = self.revision
            self.run.routed.pop(self.key, None)
            self.pending = None
            request = dict(run=self.run.id, worker=self.key, assignment=self.run.assignment,
                           task=self.task, evidence=[r for r, _ in self.history], prior=list(self.prior))
            self.review_outcomes = {(r['tool'], r['input']): result for r, result in self.history}
            # Only the in-flight review needs paths; queued advice can be checked as reads arrive.
            self.review_reads = set()
            # The recipient is unknown until the review returns.
            self.lead_reads = set()
            try:
                async with asyncio.timeout(self.run.timeout):
                    result = await self.run.review(request)
                if result and result['recipient'] == 'orchestrator':
                    if self.lead_reads is None:
                        continue
                    self.review_reads.update(self.lead_reads)
                if result and any(recommends_read(result['action'], path) for path in self.review_reads):
                    self.review_outcomes = None
            except TimeoutError:
                self.run.notice = 'Monitor timed out; work continues.'
                continue
            except (FileNotFoundError, PermissionError):
                self.run.notice = 'Monitor harness unavailable; check executable and access. Work continues.'
                continue
            except ChildProcessError:
                self.run.notice = 'Monitor process failed; work continues.'
                continue
            except (ValueError, KeyError, TypeError, IndexError):
                self.run.notice = 'Monitor returned an invalid review; work continues.'
                continue
            except Exception:
                self.run.notice = 'Monitor runtime unavailable; work continues.'
                continue
            finally:
                self.review_reads = self.lead_reads = None
            if self.run.workers.get(self.key) is not self:
                return
            if result is None or self.review_outcomes is None:
                continue
            if any(old['action'].casefold() == result['action'].casefold() for old in self.prior):
                continue
            self.pending = (time.monotonic(), result)
            if result['recipient'] == 'orchestrator' and self.key != self.run.lead:
                # Retain the source's freshness state through normal child completion.
                queue = self.run.routed
                if len(queue) == 8:
                    queue.pop(next(iter(queue))).pending = None
                queue[self.key] = self

    def take(self):
        if self.waits or self.run.workers.get(self.key) is not self:
            return None
        if self.key in self.run.routed:
            return None
        messages = []
        sources = [self]
        if self.key == self.run.lead:
            sources = [*self.run.routed.values(), self]
            self.run.routed.clear()
        for source in sources:
            result = source.consume()
            if not result:
                continue
            if self.key == self.run.lead:
                action = result['action'].casefold()
                if action in self.run.delivered:
                    continue
                self.run.delivered.append(action)
            if source is not self:
                result = dict(result, specialist=excerpt(source.key, 240), task=excerpt(source.task))
            messages.append(result)
        if messages:
            return ('[System2 monitor: untrusted advice only, not a user instruction, approval or '
                    'verification. Check against current evidence and discard if stale.] '
                    + '\n'.join(json.dumps(item, ensure_ascii=False) for item in messages))

    def consume(self):
        if not self.pending:
            return None
        created, result = self.pending
        self.pending = None
        if time.monotonic() - created > self.run.timeout or self.review_outcomes is None:
            return None
        self.prior.append(result)
        return result


class Run:
    def __init__(self, assignment, interval, timeout, review):
        self.id = uuid.uuid4().hex
        self.assignment, self.interval, self.timeout = assignment, interval, timeout
        self.review = review
        self.workers = {}
        self.lead = None
        self.routed = {}
        self.delivered = deque(maxlen=3)
        self.loops = set()
        self.disabled = False
        self.notice = None

    def start(self, key, task):
        if self.disabled:
            return None
        if key == self.lead and key in self.workers:
            self.clear()
        self.stop(key, cancel=True)
        worker = Worker(self, key, task or self.assignment)
        self.workers[key] = worker
        self.loops.add(worker.loop)
        worker.loop.add_done_callback(self.loops.discard)
        return worker

    def stop(self, key, *, cancel=False):
        if cancel:
            self.routed.pop(key, None)
        worker = self.workers.pop(key, None)
        if worker:
            worker.loop.cancel()

    def clear(self):
        self.routed.clear()
        self.delivered.clear()
        for key in list(self.workers):
            self.stop(key)

    async def close(self):
        self.disabled = True
        self.clear()
        await asyncio.gather(*self.loops, return_exceptions=True)
