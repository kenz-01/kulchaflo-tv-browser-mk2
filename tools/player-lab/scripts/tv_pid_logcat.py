"""Read a bounded, process-scoped Android log dump and select lines locally."""

import os
import re
import selectors
import subprocess
import time


MAX_LINE_BYTES = 8192


def capture_pid_logcat(pid, select_line, *, timeout, scan_limit, byte_limit,
                       line_limit=None, threadtime=False):
    if not isinstance(pid, str) or not re.fullmatch(r"[1-9]\d{0,9}", pid):
        return "pid_unavailable", ""
    if timeout <= 0:
        return "timeout", ""

    # A tail can silently drop the navigation anchor. Android filter specs
    # split on ':' and cannot select the app's compound tags reliably.
    formats = ["-v", "threadtime", "-v", "epoch"] if threadtime else ["-v", "epoch"]
    try:
        process = subprocess.Popen(
            ["adb", "logcat", "-d", *formats, "--pid", pid],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        )
    except OSError:
        return "command_unavailable", ""

    deadline = time.monotonic() + timeout
    scanned = retained = 0
    pending = b""
    lines = []
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ)
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not selector.select(remaining):
                    return "timeout", "\n".join(lines)
                chunk = os.read(process.stdout.fileno(), 8192)
                scanned += len(chunk)
                if scanned > scan_limit:
                    return "truncated", "\n".join(lines)
                parts = (pending + chunk).split(b"\n")
                pending = parts.pop()
                if not chunk and pending:
                    parts.append(pending)
                if len(pending) > MAX_LINE_BYTES:
                    return "truncated", "\n".join(lines)
                for part in parts:
                    if len(part) > MAX_LINE_BYTES:
                        return "truncated", "\n".join(lines)
                    line = part.decode("utf-8", errors="replace")
                    if not select_line(line):
                        continue
                    retained += len(line.encode("utf-8")) + 1
                    if retained > byte_limit or (line_limit is not None and len(lines) >= line_limit):
                        return "truncated", "\n".join(lines)
                    lines.append(line)
                if not chunk:
                    break
        if process.wait(timeout=max(0, deadline - time.monotonic())) != 0:
            return "command_failed", "\n".join(lines)
        return ("complete" if lines else "missing_app_telemetry"), "\n".join(lines)
    except subprocess.TimeoutExpired:
        return "timeout", "\n".join(lines)
    except OSError:
        return "command_failed", "\n".join(lines)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        process.stdout.close()
