"""Native Windows integration checks. No subscriptions or external model calls."""
import asyncio
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

from system2_compiler.monitoring.hook import endpoint, exchange, handle
from system2_compiler.monitoring.monitors import execute, review

if os.name == 'nt':
    import _winapi
    from system2_compiler.monitoring import windows


@unittest.skipUnless(os.name == 'nt', 'Windows kernel objects')
class NativeWindows(unittest.TestCase):
    def test_concurrent_leads_and_shutdown(self):
        def start(text):
            owner = subprocess.Popen([sys.executable, '-ISB', '-c', 'import time; time.sleep(30)'])
            self.addCleanup(owner.wait, 5)
            self.addCleanup(owner.kill)
            event = dict(session='lead', leadPid=owner.pid, name='start',
                         prompt='/system2 --monitor agy -- ' + text)
            self.assertEqual(handle('pi', event)['assignment'], text)
            return owner, endpoint('pi', str(owner.pid))

        def closed(path):
            deadline = time.monotonic() + 4
            while time.monotonic() < deadline:
                try:
                    _winapi.WaitNamedPipe(path, 50)
                except FileNotFoundError:
                    return
                time.sleep(.05)
            self.fail('monitor pipe survived shutdown')

        a, first = start('one')
        b, second = start('two')
        self.assertNotEqual(first, second)
        with self.assertRaises(PermissionError):
            windows.listener(first, True)
        def send(path, **fields):
            return exchange(path, dict(leadPid=a.pid if path == first else b.pid, **fields))

        self.assertEqual(exchange(first, {}), {})
        send(first, session='lead', name='wait', reason='subagent:test')
        child = dict(child=True, name='start', session='same', prompt='Task: first only')
        self.assertTrue(send(first, **child)['attached'])
        self.assertFalse(send(second, **child)['attached'])
        a.kill()
        closed(first)
        send(second, session='lead', name='wait', reason='subagent:test')
        self.assertTrue(send(second, **child)['attached'])
        send(second, session='lead', name='stop')
        closed(second)

    def test_cancel_during_review(self):
        async def cancel():
            with tempfile.TemporaryDirectory() as tmp:
                marker = Path(tmp, 'ready')
                script = f'import pathlib,time; pathlib.Path({str(marker)!r}).touch(); time.sleep(60)'
                with mock.patch('system2_compiler.monitoring.monitors.agy_args',
                                return_value=[sys.executable, '-ISB', '-c', script]):
                    task = asyncio.create_task(review('agy', None, {}))
                    async with asyncio.timeout(5):
                        while not marker.exists() and not task.done():
                            await asyncio.sleep(.02)
                    self.assertTrue(marker.exists())
                    task.cancel()
                    with self.assertRaises(asyncio.CancelledError):
                        await task

        asyncio.run(cancel())

    def test_review_tree_termination(self):
        async def exercise(mode, cwd):
            marker = Path(cwd, 'started')
            script = (
                'import os,sys,time,subprocess,pathlib; '
                'child=subprocess.Popen([sys.executable,"-ISB","-c","import time; time.sleep(60)"]); '
                'pathlib.Path("started").write_text(f"{os.getpid()} {child.pid}"); '
                + ('time.sleep(60)' if mode != 'normal' else ''))
            task = asyncio.create_task(execute([sys.executable, '-ISB', '-c', script], cwd))
            async with asyncio.timeout(5):
                while not marker.exists() and not task.done():
                    await asyncio.sleep(.02)
            if mode == 'cancel':
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
            elif mode == 'timeout':
                with self.assertRaises(TimeoutError):
                    await asyncio.wait_for(task, .1)
            else:
                await asyncio.wait_for(task, 5)
            pids = marker.read_text().split()
            self.assertTrue(pids)
            for pid in pids:
                try:
                    proc = windows.owner_handle(int(pid))
                except OSError as exc:
                    if exc.winerror != 87:
                        raise
                else:
                    try:
                        self.assertEqual(windows.kernel.WaitForSingleObject(proc, 2000), 0)
                    finally:
                        windows.kernel.CloseHandle(proc)

        for mode in ('timeout', 'cancel', 'normal'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as cwd:
                asyncio.run(exercise(mode, cwd))
