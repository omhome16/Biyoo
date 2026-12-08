import os
import signal
import subprocess
from selectors import EVENT_READ, DefaultSelector
from time import monotonic

from .files import WORKSPACE, WorkspaceError, workspace_path

OUTPUT_LIMIT = 10_000


def execute(command: str, cwd: str, timeout: int) -> dict:
    working_directory = workspace_path(cwd).resolve()
    if not working_directory.is_relative_to(WORKSPACE):
        raise WorkspaceError("The working directory must resolve inside /workspace.")
    if not working_directory.is_dir():
        raise FileNotFoundError(cwd)

    with subprocess.Popen(
        ["/bin/bash", "-c", command],
        cwd=working_directory,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    ) as process:
        return capture_output(process, timeout)


def capture_output(process: subprocess.Popen, timeout: int) -> dict:
    deadline = monotonic() + timeout
    streams = {process.stdout: bytearray(), process.stderr: bytearray()}
    timed_out = False
    try:
        with DefaultSelector() as selector:
            for pipe, tail in streams.items():
                selector.register(pipe, EVENT_READ, tail)
            while selector.get_map():
                remaining = deadline - monotonic()
                if remaining <= 0:
                    raise subprocess.TimeoutExpired(process.args, timeout)
                for key, _ in selector.select(remaining):
                    chunk = os.read(key.fd, 8192)
                    if chunk:
                        key.data.extend(chunk)
                        del key.data[:-OUTPUT_LIMIT]
                    else:
                        selector.unregister(key.fileobj)
        exit_code = process.wait(timeout=max(0, deadline - monotonic()))
    except subprocess.TimeoutExpired:
        timed_out, exit_code = True, 124
    finally:
        # Terminate children that outlive Bash, including on timeout.
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass

    return {
        "stdout": streams[process.stdout].decode("utf-8", errors="replace"),
        "stderr": streams[process.stderr].decode("utf-8", errors="replace"),
        "exit_code": exit_code,
        "timed_out": timed_out,
    }
