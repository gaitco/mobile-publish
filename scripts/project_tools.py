"""Reviewed argv execution; suppress raw tool output at the trust boundary."""
import json
import subprocess


def command(argv, values):
    if not isinstance(argv, list) or not argv or any(not isinstance(x, str) or not x for x in argv):
        raise ValueError('reviewed project commands must be nonempty argv arrays')
    try:
        return [arg.format_map(values) for arg in argv]
    except (KeyError, ValueError):
        raise ValueError('unsupported command placeholder') from None


def execute(argv, app, values, timeout=120):
    try:
        return subprocess.run(command(argv, values), cwd=app, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise ValueError('project tool timed out; inspect status before retrying') from None
    except OSError:
        raise ValueError('required project tool is unavailable; use the approved local or CI environment') from None


def evidence(argv, app, values):
    result = execute(argv, app, values)
    if result.returncode:
        raise ValueError('evidence command failed; raw logs suppressed to protect credentials and signed URLs')
    try:
        return json.loads(result.stdout)
    except ValueError:
        raise ValueError('evidence command did not return one JSON object') from None
