"""
latexonhttp.compiler
~~~~~~~~~~~~~~~~~~~~~
The Latex compiler abstraction.
Get a compilation order (dict task spec) and compiles the order.

:copyright: (c) 2017-2018 Yoan Tournade.
:license: AGPL, see LICENSE for more details.
"""

import glob
import logging
import os
import subprocess
import timeit

import glom

from latexonhttp.sandbox import (
    SandboxUnavailable,
    _configured_commands,
    build_sandbox_command,
    prepare_workspace,
    sandbox_enabled,
)
from latexonhttp.sandbox_diagnostics import (
    find_sandbox_process_issue,
    report_sandbox_diagnostic,
)
from latexonhttp.utils.processes import (
    kill_all_children_processes,
    terminate_process_group,
)
from latexonhttp.workspaces.filesystem import read_generated_file

logger = logging.getLogger(__name__)
# In seconds. A non-positive admin timeout disables the limit.
DEFAULT_COMPILE_TIMEOUT = int(os.getenv("DEFAULT_COMPILE_TIMEOUT", 100))
ADMIN_COMPILE_TIMEOUT = int(os.getenv("ADMIN_COMPILE_TIMEOUT") or 600)
if ADMIN_COMPILE_TIMEOUT <= 0:
    ADMIN_COMPILE_TIMEOUT = None

# TODO Let users access tex, latex, dvilualatex, ptex and uptexfor DVI output.
# https://tex.stackexchange.com/a/397312/122145
# TODO Support also pandoc?
AVAILABLE_LATEX_COMPILERS = [
    "pdflatex",
    "xelatex",
    "lualatex",
    "platex",
    "uplatex",
    "context",
]


def run_command(
    directory,
    command,
    timeout=DEFAULT_COMPILE_TIMEOUT,
    shell_escape=False,
    isolate=None,
    compiler_name=None,
):
    """Run one complete command tree, isolated by default.

    Bubblewrap wraps latexmk itself rather than individual TeX passes, so all
    helper processes inherit its mounts, namespace and scrubbed environment.
    An explicit isolate=False is intended only for trusted local tests/tools.
    """
    original_command = command
    is_sandboxed = sandbox_enabled(isolate)
    if is_sandboxed:
        prepare_workspace(directory)
        command = build_sandbox_command(directory, command, shell_escape=shell_escape)
    try:
        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            cwd=directory,
            text=True,
            encoding="utf-8",
            errors="replace",
            start_new_session=True,
        )
    except FileNotFoundError as error:
        if is_sandboxed:
            raise SandboxUnavailable("Cannot start Bubblewrap") from error
        raise
    started_at = timeit.default_timer()
    is_timeout = False
    stdout = ""
    try:
        out, _ = process.communicate(timeout=timeout)
        stdout = out or ""
    except subprocess.TimeoutExpired:
        logger.warning("Process timeout, terminating its process group")
        is_timeout = True
        terminate_process_group(process.pid)
        try:
            out, _ = process.communicate(timeout=2)
            stdout = out or ""
        except subprocess.TimeoutExpired:
            kill_all_children_processes(process.pid)
            out, _ = process.communicate()
            stdout = out or ""
        stdout += "Compilation timeout, process group killed\n"
    rc = process.wait()
    if is_sandboxed and rc != 0 and stdout.lstrip().startswith("bwrap:"):
        raise SandboxUnavailable(stdout.strip())
    ended_at = timeit.default_timer()
    # The full command output (LaTeX/latexmk transcript) is only useful
    # for diagnosis, so it is logged at DEBUG: it must not reach
    # the console at LOGGING_LEVEL=INFO.
    logger.debug(
        "Command %r finished with return code %d. Command output:\n%s",
        original_command,
        rc,
        stdout or "<no output>",
    )
    if is_sandboxed and rc != 0:
        diagnostic = find_sandbox_process_issue(
            stdout, _configured_commands(shell_escape)
        )
        if diagnostic:
            report_sandbox_diagnostic(
                diagnostic,
                command=original_command,
                directory=directory,
                shell_escape=shell_escape,
                compiler=compiler_name,
            )
    if rc != 0:
        logger.warning(
            "Command %r failed with return code %d",
            original_command,
            rc,
        )
    return {
        "command": original_command,
        "return_code": rc,
        "stdout": stdout,
        "duration": ended_at - started_at,
        "is_timeout": is_timeout,
    }


MAX_PDF_SIZE = int(os.getenv("MAX_PDF_SIZE") or 100 * 1024 * 1024)
MAX_LOG_FILE_SIZE = int(os.getenv("MAX_LOG_FILE_SIZE") or 10 * 1024 * 1024)


def latexToPdf(
    compilerName,
    directory,
    main_resource,
    workspace_id,
    options={},
    timeout=DEFAULT_COMPILE_TIMEOUT,
):
    if compilerName not in AVAILABLE_LATEX_COMPILERS:
        raise ValueError("Invalid compiler")
    # TODO Choose appropriate options following the compiler.
    # Copy files to tmp directory.
    # Should already be an absolute path (in our usage), but just to be sure.
    directory = os.path.abspath(directory)
    output_path = os.path.join(
        directory, main_resource["build_path"].replace(".tex", ".pdf")
    )
    logger.info(
        "Compiling %s from %s (timeout: %s)",
        main_resource["build_path"],
        directory,
        f"{timeout} s" if timeout is not None else "unlimited",
    )
    force_latexmk = glom.glom(options, "compiler.force", default=True)
    shell_escape = glom.glom(options, "compiler.shell_escape", default=False)
    if compilerName in ["context"]:
        # Here do not support multi runs or bibtex/biber commands.
        # --> do not pass nonstopmode
        # --> parse jobName / output files from Context output
        # Alternative: support many runners.
        # Arara https://github.com/cereda/arara
        # https://github.com/wtsnjp/llmk
        command = [
            compilerName,
            main_resource["build_path"],
        ]
    else:
        # Use https://mgeier.github.io/latexmk.html
        # to manage multiple runs of Latex compiler for us.
        # (Cross-references, page numbers, etc.)
        # Create the .latexmkrc configuration file.
        # We enable -synctex=1 (only useful if we
        # return the whole directory).
        # TODO Let the config be provided? (dangerous)
        #  -> After the process is hardened.
        is_dvi_compiler = compilerName in ["platex", "uplatex"]
        mainLatexCmd = "latex" if is_dvi_compiler else "pdflatex"
        # Shell escape is always explicit. Enabling it adds only the curated
        # shell, Python and pygmentize commands to the already offline sandbox.
        shell_escape_option = "-shell-escape" if shell_escape else "-no-shell-escape"
        # Option to use -halt-on-error to stop on first error.
        halt_on_error = glom.glom(options, "compiler.halt_on_error", default=False)
        bibtex_latexmk = glom.glom(options, "compiler.bibliography", default=False)
        silent = glom.glom(options, "compiler.silent", default=False)
        interaction_mode = "batchmode" if silent else "nonstopmode"
        halt_on_error_str = " -halt-on-error" if halt_on_error else ""
        latexmkrc = f"""${mainLatexCmd} = '{compilerName} {shell_escape_option} -interaction={interaction_mode}{halt_on_error_str} -file-line-error -synctex=1 %O %S';
"""
        if is_dvi_compiler:
            # pLaTeX/upLaTeX use dvipdfmx directly. Ghostscript 10's default
            # SAFER policy rejects the PDF output used by the -pdfps route.
            latexmkrc += "$dvipdf = 'dvipdfmx %O -o %D %S';\n"
        logger.debug(".latexmkrc: %s", latexmkrc)
        with open(os.path.join(directory, ".latexmkrc"), "w") as fd:
            fd.write(latexmkrc)
        # As an option, use -silent (aka -interaction=batchmode)
        command = [
            "latexmk",
            "-pdfdvi" if is_dvi_compiler else "-pdf",
        ]
        command += ["-silent"] if silent else []
        command += ["-bibtex"] if bibtex_latexmk else []
        command += ["-f"] if force_latexmk else []
        command += [main_resource["build_path"]]
    logger.debug(command)
    mainCmdOutput = run_command(
        directory,
        command,
        timeout=timeout,
        shell_escape=shell_escape,
        compiler_name=compilerName,
    )
    commandOutputs = [mainCmdOutput]
    # Return both generated PDF and compile logs.
    pdf, read_error = read_generated_file(directory, output_path, MAX_PDF_SIZE)
    if read_error and read_error["file_read_error"]["reason"] == "not_found":
        # A missing PDF is normally the result of an ordinary LaTeX error.
        read_error = None
    commandsStatusCodes = [
        commandOutput["return_code"] for commandOutput in commandOutputs
    ]
    # We do not check status codes, they are not reliable with Latexmk.
    # all(
    #     commandOutput["return_code"] in [0] for commandOutput in commandOutputs
    # )
    logger.info(output_path)
    is_timeout = any(commandOutput["is_timeout"] for commandOutput in commandOutputs)
    log_files = {}
    # Get the log files.
    for log_path in glob.glob("*.log", root_dir=directory):
        log_data, log_error = read_generated_file(
            directory, os.path.join(directory, log_path), MAX_LOG_FILE_SIZE
        )
        if log_error and read_error is None:
            read_error = log_error
        if log_data is not None:
            log_files[log_path] = log_data.decode("utf-8", errors="replace")
    if read_error:
        status = "error"
    elif force_latexmk:
        status = "ok" if pdf and not is_timeout else "ko"
    else:
        status = (
            "ok"
            if all(
                commandOutput["return_code"] in [0] for commandOutput in commandOutputs
            )
            and pdf
            else "ko"
        )
    logger.info("Compilation %s is %s: %s", workspace_id, status, commandsStatusCodes)
    return {
        # TODO Also return each command metadatas for db.
        "status": status,
        "error": read_error,
        "pdf": pdf,
        "log_files": log_files,
        "output_path": main_resource["output_path"],
        "duration": sum(commandOutput["duration"] for commandOutput in commandOutputs),
        # TODO New endpoints for new API with structure compile steps.
        "logs": "\n".join(
            [
                # TODO Display command header.
                commandOutput["stdout"]
                for commandOutput in commandOutputs
            ]
        ),
        "commands": commandOutputs,
        "is_timeout": is_timeout,
    }
