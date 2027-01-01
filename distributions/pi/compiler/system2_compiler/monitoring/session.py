"""Short-lived, event-driven review scheduler for one native worker session."""

import asyncio
from functools import partial
import json
import os
from pathlib import Path
import signal
import socket
import sys

if __name__ == '__main__':
    # The isolated launcher (-ISB) deliberately excludes cwd and user site packages.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    __package__ = 'monitoring'

from .hook import endpoint, identify, options
from .monitors import review
from .runtime import Run
from .workers import Workers


def owner_alive(pid):
    if pid <= 1:
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


async def serve(listener, host, root, owner):
    loop = asyncio.get_running_loop()
    done = asyncio.Event()
    if os.name == 'nt':
        from . import windows
        windows.contain()
        path = endpoint(host, str(owner) if host == 'pi' else root)
        os.set_handle_inheritable(listener, False)
    else:
        path = Path(listener.getsockname())
        identity = path.stat()
    run = workers = last = None

    def idle():
        # Quiet approval prompts and long tools are not session exits.
        nonlocal expiry
        if (os.name == 'nt' and host == 'pi') or (os.name != 'nt' and owner_alive(owner)):
            expiry = loop.call_later(1800, idle)
        else:
            done.set()

    expiry = loop.call_later(10, done.set)

    def disable():
        # Keep suppressing repeated agy activation prompts until Stop, but
        # a pending-only bridge has already seen its lead stop.
        if host != 'agy' or not run or not run.workers:
            done.set()
        if run:
            run.disabled = True
            run.clear()

    if os.name != 'nt':
        for sig in (signal.SIGHUP, signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, done.set)
        loop.add_signal_handler(signal.SIGUSR1, disable)

    async def process(event):
        nonlocal run, workers, last, expiry
        # Fail closed on a new, unmonitored prompt. agy repeats lastUserInput on every call.
        identifier, _, prompt = identify(host, event)
        if identifier != root and not (host == 'pi' and event.get('child')):
            return {}
        if host == 'agy' and prompt == last:
            prompt = None
        if prompt is not None:
            if run:
                await run.close()
            last = prompt
            try:
                config = options(host, prompt)
            except ValueError as exc:
                done.set()
                return {'notice': f'Monitor inactive: {exc}'}
            if not config:
                done.set()
                return {}
            monitor, model = config.pop('host'), config.pop('model')
            run = Run(**config, review=partial(review, monitor, model))
            run.notice = f'System2 monitoring active: {monitor}.'
            if os.name == 'nt':
                run.notice += f' Stop this bridge with taskkill /F /PID {os.getpid()}.'
            else:
                run.notice += f' Disable with kill -USR1 {os.getpid()}.'
            if host == 'codex':
                run.notice += (
                    ' For each monitored spawn_agent, state the bounded objective and restrictions '
                    'on the first line of the handoff as "System2 scope: <objective>; <limits>". '
                    'For opaque handoffs also express both in a unique, non-sensitive task_name '
                    'like s2_review_parser_diff__no_edits. Keep the full handoff and permissions unchanged.'
                )
            workers = Workers(run, host, root)
        if not run or done.is_set():
            return {}
        if run.disabled:
            if event.get('hookEventName') == 'Stop' and event.get('conversationId') == root:
                done.set()
            return {}
        was_active = len(run.workers) > int(workers.background)
        advice = workers.handle(event)
        # Pending handoffs get one idle window, never renewed by the owner's
        # liveness or repeated Stop events. Registration restores normal expiry.
        active = len(run.workers) > int(workers.background)
        if was_active or active:
            expiry.cancel()
            # A background lead can resume after its last specialist stops.
            expiry = loop.call_later(1800, idle if active else done.set)
        result = {'advice': advice} if advice else {}
        if host == 'pi' and event.get('child') and event['name'] == 'start':
            result['attached'] = identifier in run.workers
        if host == 'pi' and prompt is not None:
            result['assignment'] = run.assignment
        if host != 'agy' or event['hookEventName'] == 'PreInvocation':
            lead_event = (not event.get('child') and (event.get('agent_id') or root) == root
                          and event.get('conversationId', root) == root)
            activity = run.activity() if lead_event else None
            if run.notice or activity:
                result['notice'] = ' '.join(filter(None, (run.notice, activity)))
                run.notice = None
        pending = host == 'agy' and (workers.handoffs or run.routed)
        if (not run.workers and not pending) or (host == 'pi' and root not in run.workers):
            done.set()
        return result

    lock = asyncio.Lock()

    async def dispatch(event):
        async with lock:
            try:
                return await process(event)
            except (ValueError, KeyError, TypeError, AttributeError, OSError):
                if run:
                    run.notice = 'System2 monitor missed an event.'
                return {}

    async def receive(reader, writer):
        try:
            event = json.loads(await asyncio.wait_for(reader.readline(), 2))
            result = await dispatch(event)
            writer.write(json.dumps(result).encode())
            await writer.drain()
        except (ValueError, KeyError, TypeError, OSError, TimeoutError):
            if run:
                run.notice = 'System2 monitor missed an event.'
        finally:
            writer.close()

    try:
        if os.name == 'nt':
            await windows.serve(listener, path, dispatch, done, owner if host == 'pi' else None)
        else:
            async with await asyncio.start_unix_server(receive, sock=listener, limit=16 << 20):
                await done.wait()
    finally:
        expiry.cancel()
        # Python 3.13+ may have already removed it. Never unlink a replacement.
        if os.name != 'nt' and path.exists() and os.path.samestat(identity, path.stat()):
            path.unlink(missing_ok=True)
        if run:
            await run.close()


if __name__ == '__main__':
    fd = int(sys.argv[1])
    asyncio.run(serve(fd if os.name == 'nt' else socket.socket(fileno=fd),
                      sys.argv[2], sys.argv[3], int(sys.argv[4])))
