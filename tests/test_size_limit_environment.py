"""
tests.test_size_limit_environment
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
Size limits accept the empty environment values supplied by Docker Compose.

:copyright: (c) 2026 Yoan Tournade.
:license: AGPL, see LICENSE for more details.
"""

import json
import os
import subprocess
import sys

SIZE_LIMIT_VARIABLES = (
    "MAX_PDF_SIZE",
    "MAX_LOG_FILE_SIZE",
    "MAX_RESOURCE_SIZE",
    "MAX_TOTAL_RESOURCE_SIZE",
)
DEFAULT_SIZE_LIMITS = {
    "MAX_PDF_SIZE": 100 * 1024 * 1024,
    "MAX_LOG_FILE_SIZE": 10 * 1024 * 1024,
    "MAX_RESOURCE_SIZE": 50 * 1024 * 1024,
    "MAX_TOTAL_RESOURCE_SIZE": 500 * 1024 * 1024,
}


def read_size_limits(overrides):
    env = os.environ.copy()
    for variable in SIZE_LIMIT_VARIABLES:
        env.pop(variable, None)
    env.update(overrides)
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            """
import json
from latexonhttp import compiler
from latexonhttp.resources import fetching

print(json.dumps({
    "MAX_PDF_SIZE": compiler.MAX_PDF_SIZE,
    "MAX_LOG_FILE_SIZE": compiler.MAX_LOG_FILE_SIZE,
    "MAX_RESOURCE_SIZE": fetching.MAX_RESOURCE_SIZE,
    "MAX_TOTAL_RESOURCE_SIZE": fetching.MAX_TOTAL_RESOURCE_SIZE,
}))
""",
        ],
        check=True,
        capture_output=True,
        text=True,
        env=env,
    )
    return json.loads(result.stdout)


def test_empty_size_limits_use_code_defaults():
    overrides = dict.fromkeys(SIZE_LIMIT_VARIABLES, "")

    assert read_size_limits(overrides) == DEFAULT_SIZE_LIMITS


def test_explicit_size_limits_are_preserved():
    overrides = {
        "MAX_PDF_SIZE": "101",
        "MAX_LOG_FILE_SIZE": "102",
        "MAX_RESOURCE_SIZE": "0",
        "MAX_TOTAL_RESOURCE_SIZE": "0",
    }

    assert read_size_limits(overrides) == {
        "MAX_PDF_SIZE": 101,
        "MAX_LOG_FILE_SIZE": 102,
        "MAX_RESOURCE_SIZE": 0,
        "MAX_TOTAL_RESOURCE_SIZE": 0,
    }
