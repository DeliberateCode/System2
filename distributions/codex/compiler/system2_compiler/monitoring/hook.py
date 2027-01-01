"""First-party native hook. No host configuration writes, project imports or shell input."""

import asyncio
import hashlib
import json
import math
import os
from pathlib import Path
import re
import socket
import stat
import subprocess
import sys

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    __package__ = 'monitoring'

COMMAND = {'claude': '/system2:run', 'codex': '$system2:system2', 'pi': '/system2', 'agy': '/system2'}


def options(host, prompt):
    """Parse only the reserved leading block. Never search the assignment for options."""
    words = iter(re.finditer(r'\S+', prompt))
    first, flag = next(words, None), next(words, None)
    if not first or first[0] != COMMAND[host]:
        return None
    if flag and flag[0] == '--no-default':
        flag = next(words, None)
    if not flag or flag[0] != '--monitor':
        return None
    monitor = next(words, None)
    if not monitor or monitor[0] not in COMMAND:
        raise ValueError('Expected --monitor claude|pi|codex|agy.')
    config = {'host': monitor[0], 'model': None, 'interval': 900, 'timeout': 45}
    seen = {'--monitor'}
    for token in words:
        name = token[0]
        if name in seen:
            raise ValueError('Duplicate monitoring option.')
        if name not in ('--interval', '--monitor-timeout', '--monitor-model'):
            if name == '--':
                token = next(words, None)
                if not token:
                    break
            elif name.startswith('--'):
                raise ValueError('Unknown monitoring option. Use -- before a literal task.')
            config['assignment'] = prompt[token.start():]
            return config
        seen.add(name)
        value = next(words, None)
        if not value:
            break
        if name == '--monitor-model':
            pattern = r'[\w.-]+/[\w.+:/-]+' if monitor[0] == 'pi' else r'[\w][\w./:@+\[\]-]*'
            if value[0].startswith('-') or not re.fullmatch(pattern, value[0]):
                raise ValueError('Invalid monitor model. Pi requires an exact provider/id.')
            config['model'] = value[0]
        else:
            try:
                seconds = float(value[0])
            except ValueError:
                seconds = 0
            if not math.isfinite(seconds) or seconds <= 0:
                raise ValueError('Monitoring intervals and timeouts must be positive seconds.')
            config[name.split('-')[-1]] = seconds
    raise ValueError('Monitoring requires a task and a value for each option.')


def endpoint(host, session, create=False):
    digest = hashlib.sha256(session.encode()).hexdigest()[:32]
    if os.name == 'nt':
        from .windows import sid_string, user_sid
        return rf'\\.\pipe\system2-monitor-{sid_string(user_sid())}-{host}-{digest}'
    directory = Path('/tmp') / f'system2-monitor-{os.getuid()}'
    if create:
        directory.mkdir(mode=0o700, exist_ok=True)
    info = directory.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise PermissionError('Unsafe monitor directory')
    return str(directory / f'{host}-{digest}.sock')


def exchange(path, event):
    if os.name == 'nt':
        from . import windows
        return asyncio.run(windows.exchange(path, event))
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(2)
        client.connect(path)
        client.sendall(json.dumps(event).encode() + b'\n')
        with client.makefile('rb') as stream:
            return json.load(stream)


def launch(path, host, root, owner):
    # Bind before spawning, so the first native event can connect without a polling loop.
    def spawn(fd, **kwargs):
        subprocess.Popen([sys.executable, '-ISB', str(Path(__file__).with_name('session.py')),
                          str(fd), host, root, str(owner)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, **kwargs)

    if os.name == 'nt':
        import _winapi
        from . import windows
        handle = windows.listener(path, True)
        try:
            os.set_handle_inheritable(handle, True)
            info = subprocess.STARTUPINFO(lpAttributeList={'handle_list': [handle]})
            spawn(handle, startupinfo=info, creationflags=subprocess.CREATE_NO_WINDOW)
        finally:
            _winapi.CloseHandle(handle)
        return
    with socket.socket(socket.AF_UNIX) as listener:
        listener.bind(path)
        listener.listen()
        fd = listener.fileno()
        try:
            spawn(fd, pass_fds=(fd,), start_new_session=True)
        except OSError:
            os.unlink(path)
            raise


def response(host, event, result):
    if host == 'pi':
        return result
    message = result.get('notice')
    advice = result.get('advice')
    if host == 'agy':
        context = '\n'.join(filter(None, (message, advice)))
        if context and event['hookEventName'] == 'PreInvocation':
            return {'injectSteps': [{'systemMessage': {'systemMessage': context}}]}
        return {}
    output = {'systemMessage': message} if message else {}
    if event['hook_event_name'] == 'UserPromptSubmit' and message:
        advice = message
    if advice:
        output['hookSpecificOutput'] = {'hookEventName': event['hook_event_name'], 'additionalContext': advice}
    return output


def identify(host, event):
    prompt = None
    if host == 'pi':
        root = event['session']
        session = str(event['leadPid'])
        if event['name'] == 'start' and not event.get('child'):
            prompt = event['prompt']
    elif host == 'agy':
        root = session = event.get('rootConversationId') or event['conversationId']
        if root == event['conversationId'] and event['hookEventName'] == 'PreInvocation':
            prompt = event.get('lastUserInput')
    else:
        root = session = event['session_id']
        if event['hook_event_name'] == 'UserPromptSubmit' and not event.get('agent_id'):
            prompt = event['prompt']
    return root, session, prompt


def handle(host, event, parent=None):
    if os.environ.get('S2_META_REVIEW'):
        return {}
    root, session, prompt = identify(host, event)
    if not session:
        return {}
    phase = 'communication failed'
    try:
        if sys.version_info < (3, 11) or os.name not in ('posix', 'nt'):
            if not prompt or not options(host, prompt):
                return {}
            raise ValueError('Unsupported platform or Python version; use Windows or POSIX and Python 3.11+.')
        try:
            # Forward even invalid replacement prompts so old work is always retired.
            result = exchange(endpoint(host, session), event)
        except (FileNotFoundError, ConnectionRefusedError) as exc:
            if not prompt or not options(host, prompt):
                if host == 'pi' and not event.get('child') and event['name'] not in ('start', 'stop'):
                    return {'notice': 'System2 monitor communication failed: runtime disconnected.', 'disconnected': True}
                return {}
            phase = 'runtime startup failed'
            path = endpoint(host, session, create=True)
            if isinstance(exc, ConnectionRefusedError):
                os.unlink(path)
            owner = event['leadPid'] if host == 'pi' else (parent or os.getppid())
            launch(path, host, root, owner)
            result = exchange(path, event)
        return response(host, event, result)
    except (ImportError, AttributeError, NotImplementedError, PermissionError):
        message = 'System2 monitor unavailable: required runtime capability or access missing.'
    except (json.JSONDecodeError, EOFError):
        message = 'System2 monitor communication failed: invalid response.'
    except ValueError as exc:
        message = f'Monitor inactive: {exc}'
    except OSError:
        message = f'System2 monitor {phase}; work continues.'
    if not (prompt and '--monitor' in prompt) and not (host == 'pi' and not event.get('child')):
        return {}
    return response(host, event, {'notice': message})


if __name__ == '__main__':
    try:
        parent = int(sys.argv[2]) if len(sys.argv) > 2 and sys.argv[2].isascii() and sys.argv[2].isdigit() else None
        print(json.dumps(handle(sys.argv[1], json.load(sys.stdin.buffer), parent)))
    except (KeyError, TypeError, ValueError, AttributeError):
        print('System2 monitor: unsupported event', file=sys.stderr)
        print('{}')
