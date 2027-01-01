"""Windows-only handle security, local pipe transport and process-tree containment."""

import _winapi
import asyncio
from asyncio.windows_utils import PipeHandle
import ctypes as c
from ctypes import wintypes as w
import json
import msvcrt
import os
from pathlib import Path
import subprocess
import sys

kernel = c.WinDLL('kernel32', use_last_error=True)
security = c.WinDLL('advapi32', use_last_error=True)
kernel.CreateJobObjectW.restype = kernel.OpenProcess.restype = w.HANDLE
kernel.CreateFileW.restype = w.HANDLE


def check(ok):
    if not ok:
        raise c.WinError(c.get_last_error())


def user_sid():
    # GetCurrentProcessToken pseudo handle, TokenUser (SID_AND_ATTRIBUTES).
    token = w.HANDLE(-4)
    size = w.DWORD()
    security.GetTokenInformation(token, 1, None, 0, c.byref(size))
    buf = c.create_string_buffer(size.value)
    check(security.GetTokenInformation(token, 1, buf, size, c.byref(size)))
    return buf


def sid_string(user):
    value = w.LPWSTR()
    check(security.ConvertSidToStringSidW(c.c_void_p.from_buffer(user), c.byref(value)))
    try:
        return value.value
    finally:
        kernel.LocalFree(value)


def require_owner(handle):
    # Check the opened object, not a path that could change before use.
    owner, descriptor = c.c_void_p(), c.c_void_p()
    error = security.GetSecurityInfo(w.HANDLE(handle), 1, 1, c.byref(owner),
                                     None, None, None, c.byref(descriptor))
    if error:
        raise c.WinError(error)
    try:
        user = user_sid()
        if not owner or not security.EqualSid(owner, c.c_void_p.from_buffer(user)):
            raise PermissionError('Foreign monitor object')
    finally:
        kernel.LocalFree(descriptor)


class Attributes(c.Structure):
    _fields_ = [('length', w.DWORD), ('descriptor', c.c_void_p), ('inherit', w.BOOL)]


def listener(path, first):
    sid = sid_string(user_sid())
    descriptor = c.c_void_p()
    # Protected DACL, explicit owner (even for elevated users). No network clients.
    acl = f'O:{sid}D:P(A;;GA;;;{sid})'
    check(security.ConvertStringSecurityDescriptorToSecurityDescriptorW(
        acl, 1, c.byref(descriptor), None))
    try:
        attributes = Attributes(c.sizeof(Attributes), descriptor, False)
        mode = _winapi.PIPE_ACCESS_DUPLEX | _winapi.FILE_FLAG_OVERLAPPED
        if first:
            mode |= 0x80000  # FILE_FLAG_FIRST_PIPE_INSTANCE
        return _winapi.CreateNamedPipe(path, mode, 8, 255, 65536, 65536, 0, c.addressof(attributes))
    finally:
        kernel.LocalFree(descriptor)


async def read_line(io, pipe):
    data = bytearray()
    while not data.endswith(b'\n'):
        chunk = await io.recv(pipe, 65536)
        if not chunk or len(data) + len(chunk) > 16 << 20:
            raise ConnectionError
        data.extend(chunk)
    return json.loads(data)


async def exchange(path, event):
    # Don't allow a counterfeit server to impersonate the hook. Check ownership
    # before sending even the first byte. Never deserialize executable objects.
    async with asyncio.timeout(2):
        while True:
            try:
                handle = _winapi.CreateFile(path, _winapi.GENERIC_READ | _winapi.GENERIC_WRITE,
                                            0, 0, _winapi.OPEN_EXISTING,
                                            _winapi.FILE_FLAG_OVERLAPPED | 0x100000, 0)
                break
            except OSError as exc:
                if exc.winerror != 231:  # ERROR_PIPE_BUSY
                    raise
                await asyncio.sleep(.01)
        with PipeHandle(handle) as pipe:
            require_owner(handle)
            io = asyncio.get_running_loop()._proactor
            await io.send(pipe, json.dumps(event).encode() + b'\n')
            return await read_line(io, pipe)


async def serve(handle, path, dispatch, done, owner):
    io = asyncio.get_running_loop()._proactor

    async def receive(pipe):
        with pipe:
            try:
                async with asyncio.timeout(2):
                    event = await read_line(io, pipe)
                result = await dispatch(event)
                async with asyncio.timeout(2):
                    await io.send(pipe, json.dumps(result).encode() + b'\n')
            except (OSError, ValueError):
                pass

    async def accept():
        pipe = PipeHandle(handle)
        try:
            while True:
                try:
                    await io.accept_pipe(pipe)
                except OSError as exc:
                    if exc.winerror != 232:  # ERROR_NO_DATA: hook went away before accept
                        raise
                    abandoned, pipe = pipe, PipeHandle(listener(path, False))
                    abandoned.close()
                    continue
                # Keep the name continuously reserved, including between clients.
                connected, pipe = pipe, PipeHandle(listener(path, False))
                group.create_task(receive(connected))
        finally:
            pipe.close()

    async def watch_parent():
        # A PID can be reused. Wait on the original process, not its number.
        parent = owner_handle(owner)
        try:
            await io.wait_for_handle(parent.value)
            done.set()
        finally:
            kernel.CloseHandle(parent)

    async with asyncio.TaskGroup() as group:
        accepting = group.create_task(accept())
        if owner:
            watching = group.create_task(watch_parent())
        await done.wait()
        accepting.cancel()
        if owner:
            watching.cancel()


def owner_handle(pid):
    handle = kernel.OpenProcess(0x100000, False, pid)  # SYNCHRONIZE only
    check(handle)
    return w.HANDLE(handle)


def metadata(path):
    # OPEN_REPARSE_POINT: do not follow a final symlink or read a device/pipe.
    if not Path(path).drive.endswith(':') or ':' in path[2:]:
        raise PermissionError
    handle = kernel.CreateFileW(path, 0x80000000, 7, None, 3, 0x00200000, None)
    if handle == w.HANDLE(-1).value:
        raise c.WinError(c.get_last_error())
    try:
        attributes = (w.DWORD * 2)()  # FileAttributeTagInfo
        check(kernel.GetFileInformationByHandleEx(w.HANDLE(handle), 9, attributes, c.sizeof(attributes)))
        if attributes[0] & 0x400 or kernel.GetFileType(w.HANDLE(handle)) != 1:
            raise PermissionError
        require_owner(handle)
        return msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except BaseException:
        _winapi.CloseHandle(handle)
        raise


def contain():
    # This process is the sole job handle holder. Join before starting any
    # children: even an immediate grandchild cannot race assignment. Nested
    # jobs let each review end independently of the enclosing session.
    job = w.HANDLE(kernel.CreateJobObjectW(None, None))
    check(job)
    size = 144 if c.sizeof(w.HANDLE) == 8 else 112
    limits = c.create_string_buffer(size)  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
    w.DWORD.from_buffer(limits, 16).value = 0x2000  # KILL_ON_JOB_CLOSE
    check(kernel.SetInformationJobObject(job, 9, limits, size))
    check(kernel.AssignProcessToJobObject(job, w.HANDLE(-1)))
    # Intentionally retain the non-inheritable handle until process exit.


if __name__ == '__main__':
    contain()
    sys.exit(subprocess.call(sys.argv[1:]))
