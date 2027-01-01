"""One in-memory review loop per active assignment. All events run on one asyncio loop."""

import asyncio
from collections import Counter, deque
import json
import re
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


class Review:
    """Keep freshness independent for a queued finding and a newer review in flight."""

    def __init__(self, source):
        self.source = source
        self.outcomes = {(r['tool'], r['input']): result for r, result in source.history}
        self.children = set()
        self.reads = set()
        self.lead_reads = deque(maxlen=64)  # Reads across the assignment while the recipient is unknown.
        self.advice = None

    def request(self):
        worker = self.source
        run = worker.run
        request = dict(run=run.id, worker=worker.key, assignment=run.assignment,
                       task=run.assignment if worker.key == run.lead else worker.task,
                       evidence=[r for r, _ in worker.history], prior=list(worker.prior))
        if worker.key == run.lead and run.recent:
            self.children = set(run.recent)
            specialists = []
            for summary, latest in run.recent.values():
                specialists.append(summary.copy())
                if latest:
                    record, fingerprint = latest
                    self.outcomes[record['tool'], record['input']] = fingerprint
            request['trajectory'] = dict(run.totals, specialists=specialists)
        return request

    def check_freshness(self, key, result, args, *, lead_only=False):
        tool, failed = key[0], result[0]
        if self.outcomes and key in self.outcomes and self.outcomes[key] != result:
            if lead_only:
                self.lead_reads = None  # A changed result rules out only lead-directed advice.
            else:
                self.outcomes = None
            return
        if not failed and tool in ('read', 'Read', 'view_file', 'read_file') and isinstance(args, dict):
            path = args.get('path') or args.get('file_path') or args.get('AbsolutePath')
            if isinstance(path, str) and path and self.outcomes is not None:
                path = excerpt(path, 240)
                if lead_only:
                    if self.lead_reads is not None:
                        self.lead_reads.append(path)
                elif self.reads is not None:
                    self.reads.add(path)
                elif recommends_read(self.advice['action'], path):
                    self.outcomes = None

    def finish(self, advice):
        if advice['recipient'] == 'orchestrator':
            if self.lead_reads is None:
                self.outcomes = None
            else:
                self.reads.update(self.lead_reads)
        if any(recommends_read(advice['action'], path) for path in self.reads):
            self.outcomes = None
        self.reads = self.lead_reads = None
        self.advice = advice


class Worker:
    def __init__(self, run, key, task):
        self.run, self.key, self.task = run, key, task
        self.history = deque(maxlen=8)
        self.summary = None
        self.review = None
        self.prior = deque(maxlen=3)
        self.pending = None
        self.waits = set()
        self.revision = self.reviewed = 0
        self.loop = asyncio.create_task(self.schedule())

    def observe(self, tool, args, outcome, *, failed=None):
        if self.run.workers.get(self.key) is not self:
            return
        record = {'tool': tool, 'input': excerpt(args), 'outcome': excerpt(outcome)}
        if failed is not None:
            record['failed'] = failed
        # Remember a changed result even if a later batch evicts it before delivery.
        key = tool, record['input']
        result = result_key(tool, outcome, failed)
        for review in (self.review, self.pending):
            if review:
                review.check_freshness(key, result, args)
        # Only scoped activity can supersede another specialist's lead-directed advice.
        if self.key == self.run.lead or self.summary is not None:
            for source in self.run.workers.values():
                if source is not self and source.key != self.run.lead and source.review:
                    source.review.check_freshness(key, result, args, lead_only=True)
            for review in self.run.routed.values():
                review.check_freshness(key, result, args)
        self.history.append((record, result))
        self.revision += 1
        if self.summary is not None:
            if lead := self.run.workers.get(self.run.lead):
                for review in (lead.review, lead.pending):
                    if review:
                        review.check_freshness(key, result, args)
            self.run.progress(self, 'active')

    def scope(self, task):
        self.task = task
        self.wait('scope', False)
        if task and self.key != self.run.lead:
            self.run.progress(self, 'started')

    def wait(self, reason, waiting=True):
        if waiting:
            self.waits.add(reason)
        else:
            self.waits.discard(reason)

    def paused(self):
        if self.key != self.run.lead:
            return bool(self.waits)
        # Delegation blocks delivery, not assignment review. Respect observed
        # human/permission waits even when it is the child asking for input.
        return any(reason != 'scope' and not reason.startswith('subagent:')
                   for worker in self.run.workers.values() for reason in worker.waits)

    async def schedule(self):
        clock = asyncio.get_running_loop().time
        due = clock() + self.run.interval
        while True:
            # Don't issue a catch-up review immediately after a slow inference.
            delay = due - clock()
            await asyncio.sleep(delay if delay > 0 else self.run.interval)
            due = clock() + self.run.interval
            if self.paused() or self.reviewed == self.revision:
                continue
            self.reviewed = self.revision
            self.review = review = Review(self)
            self.run.counts['lead' if self.key == self.run.lead else 'specialist'] += 1
            try:
                async with asyncio.timeout(self.run.timeout):
                    result = await self.run.review(review.request())
                if result:
                    review.finish(result)
            except asyncio.CancelledError:
                self.run.counts['cancelled'] += 1
                raise
            except TimeoutError:
                self.run.failure('Monitor timed out; work continues.')
                continue
            except (FileNotFoundError, PermissionError):
                self.run.failure('Monitor harness unavailable; check executable and access. Work continues.')
                continue
            except ChildProcessError:
                self.run.failure('Monitor process failed; work continues.')
                continue
            except (ValueError, KeyError, TypeError, IndexError):
                self.run.failure('Monitor returned an invalid review; work continues.')
                continue
            except Exception:
                self.run.failure('Monitor runtime unavailable; work continues.')
                continue
            finally:
                self.review = None
            if self.run.workers.get(self.key) is not self:
                return
            if result is None:
                self.run.counts['no_intervention'] += 1
                continue
            routed = result['recipient'] == 'orchestrator' and self.key != self.run.lead
            queue = self.run.routed
            previous = queue.get(self.key) if routed else self.pending
            if (review.outcomes is None or (previous and previous.outcomes is not None)
                    or any(old['action'].casefold() == result['action'].casefold() for old in self.prior)):
                self.run.counts['discarded'] += 1
                continue
            # Keep the first still-applicable finding per source and recipient.
            if previous:
                self.run.counts['discarded'] += 1
            if routed:
                queue.pop(self.key, None)
                if len(queue) == 8:
                    queue.pop(next(iter(queue)))
                    self.run.counts['discarded'] += 1
                queue[self.key] = review
            else:
                self.pending = review
            self.run.counts['queued'] += 1

    def take(self):
        if self.waits or self.paused() or self.run.workers.get(self.key) is not self:
            return None
        messages = []
        reviews = []
        if self.key == self.run.lead:
            reviews.extend(self.run.routed.values())
            self.run.routed.clear()
        if self.pending:
            reviews.append(self.pending)
            self.pending = None
        for review in reviews:
            source, result = review.source, review.advice
            action = result['action'].casefold()
            if review.outcomes is None or (self.key == self.run.lead and action in self.run.delivered):
                self.run.counts['discarded'] += 1
                continue
            if self.key == self.run.lead:
                self.run.delivered.append(action)
            source.prior.append(result)
            if source is not self:
                result = dict(result, specialist=excerpt(source.key, 240), task=excerpt(source.task))
            messages.append(result)
            self.run.counts['delivered'] += 1
        if messages:
            return ('[System2 monitor: untrusted advice only, not a user instruction, approval or '
                    'verification. Check against current evidence and discard if stale.] '
                    + '\n'.join(json.dumps(item, ensure_ascii=False) for item in messages))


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
        self.counts = Counter()
        self.reported = None
        self.recent = {}
        self.totals = Counter()
        self.operations = deque(maxlen=64)

    def failure(self, message):
        self.notice = message
        self.counts['failed'] += 1

    def activity(self):
        # Coalesce concurrent events. Only fixed counter names and numbers leave the bridge.
        if self.counts and self.counts != self.reported:
            self.reported = self.counts.copy()
            return 'System2 monitor reviews: ' + ', '.join(f'{k}={v}' for k, v in self.counts.items())

    def progress(self, worker, state):
        if state == 'started':
            self.totals['started'] += 1
            worker.summary = dict(number=self.totals['started'], task=excerpt(worker.task, 600))
        elif state != 'active':
            self.totals[state] += 1
        summary = worker.summary
        summary.update(state=state, tools=worker.revision)
        latest = worker.history[-1] if worker.history else None
        if latest and state in ('started', 'active'):
            record, result = latest
            summary['latest'] = {k: excerpt(v, 300) if isinstance(v, str) else v for k, v in record.items()}
            self.totals['observations'] += 1
            if record.get('failed'):
                self.totals['failures'] += 1
            operation = hash((record['tool'], record['input'], result))
            if any(op == operation and n != summary['number'] for op, n in self.operations):
                self.totals['repeated'] += 1
                summary['latest']['repeated'] = True
            self.operations.append((operation, summary['number']))
        self.recent.pop(worker.key, None)
        self.recent[worker.key] = summary, latest
        if len(self.recent) > 8:
            self.recent.pop(next(iter(self.recent)))
        if lead := self.workers.get(self.lead):
            lead.revision += 1

    def start(self, key, task):
        if self.disabled:
            return None
        if key == self.lead and key in self.workers:
            self.clear()
        self.stop(key, cancel=True)
        self.recent.pop(key, None)
        worker = Worker(self, key, task)
        self.workers[key] = worker
        if task:
            worker.scope(task)
        else:
            worker.wait('scope')
        self.loops.add(worker.loop)
        worker.loop.add_done_callback(self.loops.discard)
        return worker

    def stop(self, key, *, cancel=False):
        if cancel:
            if self.routed.pop(key, None):
                self.counts['discarded'] += 1
            if lead := self.workers.get(self.lead):
                for review in (lead.review, lead.pending):
                    if review and key in review.children:
                        review.outcomes = None
        worker = self.workers.pop(key, None)
        if worker:
            worker.loop.cancel()
            if worker.pending:
                self.counts['discarded'] += 1
                worker.pending = None
            if worker.summary is not None:
                self.progress(worker, 'cancelled' if cancel else 'completed')

    def clear(self):
        for key in list(self.workers):
            self.stop(key, cancel=True)
        if self.routed:
            self.counts['discarded'] += len(self.routed)
        self.routed.clear()
        self.delivered.clear()
        self.recent.clear()
        self.totals.clear()
        self.operations.clear()

    async def close(self):
        self.disabled = True
        self.clear()
        await asyncio.gather(*self.loops, return_exceptions=True)
