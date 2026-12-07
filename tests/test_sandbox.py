import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from latexonhttp import compiler, sandbox

BWRAP_AVAILABLE = shutil.which("bwrap") is not None


def _bwrap_namespaces_available():
    """Probe whether Bubblewrap can actually create user namespaces here.

    bwrap may be installed while the kernel forbids unprivileged user
    namespaces (e.g. hardened LLM/CI containers).
    """
    if not BWRAP_AVAILABLE:
        return False
    probe = subprocess.run(
        [
            os.getenv("LATEX_BWRAP_PATH", "bwrap"),
            "--unshare-all",
            "--ro-bind",
            "/",
            "/",
            "/bin/true",
        ],
        capture_output=True,
        text=True,
    )
    return probe.returncode == 0


BWRAP_NAMESPACES_AVAILABLE = _bwrap_namespaces_available()
if os.getenv("LATEX_REQUIRE_SANDBOX_TESTS") == "1":
    if not BWRAP_AVAILABLE:
        raise RuntimeError(
            "Sandbox tests are required, but Bubblewrap is not installed"
        )
    if not BWRAP_NAMESPACES_AVAILABLE:
        raise RuntimeError(
            "Sandbox tests are required, but Bubblewrap cannot create namespaces."
            " Fix the host/container policy before accepting untrusted compilations."
        )


def test_missing_bubblewrap_fails_closed(tmp_path, monkeypatch):
    monkeypatch.delenv("LATEX_BWRAP_PATH", raising=False)
    monkeypatch.setattr(shutil, "which", lambda _command: None)

    with pytest.raises(sandbox.SandboxUnavailable):
        sandbox.build_sandbox_command(tmp_path, ["latexmk", "main.tex"])


def test_seccomp_profile_only_adds_pivot_root():
    profile_path = Path(__file__).parents[1] / "container" / "seccomp-bubblewrap.json"
    profile = json.loads(profile_path.read_text())
    pivot_root_rules = [
        rule for rule in profile["syscalls"] if rule.get("names") == ["pivot_root"]
    ]

    assert profile["defaultAction"] == "SCMP_ACT_ERRNO"
    assert len(pivot_root_rules) == 1
    assert pivot_root_rules[0]["action"] == "SCMP_ACT_ALLOW"
    assert "includes" not in pivot_root_rules[0]
    assert "excludes" not in pivot_root_rules[0]


def test_rootless_override_is_limited_to_latex_container():
    override = (Path(__file__).parents[1] / "docker-compose.rootless.yml").read_text()

    assert override.count("- SYS_ADMIN") == 1
    assert "privileged: true" not in override
    assert "seccomp=unconfined" not in override
    assert "cap_add" in override


def test_prepare_workspace_seeds_independent_luaotfload_caches(tmp_path, monkeypatch):
    template = tmp_path / "template"
    names = template / "luatex-cache" / "generic" / "names"
    names.mkdir(parents=True)
    (names / "luaotfload-names.lua.gz").write_bytes(b"database")
    (names / "luaotfload-names.luc").write_bytes(b"bytecode")
    monkeypatch.setattr(sandbox, "LUAOTFLOAD_CACHE_TEMPLATE", str(template))

    workspaces = [tmp_path / "first", tmp_path / "second"]
    for workspace in workspaces:
        workspace.mkdir()
        sandbox.prepare_workspace(workspace)

    relative_names = Path(".texlive/texmf-var/luatex-cache/generic/names")
    for workspace in workspaces:
        assert (workspace / relative_names / "luaotfload-names.lua.gz").is_file()
        assert (workspace / relative_names / "luaotfload-names.luc").is_file()

    (workspaces[0] / relative_names / "luaotfload-names.luc").write_bytes(
        b"job-local-change"
    )
    assert (names / "luaotfload-names.luc").read_bytes() == b"bytecode"
    assert (
        workspaces[1] / relative_names / "luaotfload-names.luc"
    ).read_bytes() == b"bytecode"


def test_prepare_workspace_without_cache_template_keeps_cold_start(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(sandbox, "LUAOTFLOAD_CACHE_TEMPLATE", str(tmp_path / "missing"))
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    sandbox.prepare_workspace(workspace)

    assert (workspace / ".home").is_dir()
    for cache_directory in ("texmf", "texmf-var", "texmf-config"):
        assert (workspace / ".texlive" / cache_directory).is_dir()
    assert not (workspace / ".texlive/texmf-var/luatex-cache").exists()


def test_sandbox_mounts_only_current_workspace_and_allowlisted_binaries(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("LATEX_BWRAP_PATH", "/usr/bin/bwrap")
    monkeypatch.setattr(
        sandbox, "_public_executable", lambda command: f"/usr/bin/{command}"
    )

    command = sandbox.build_sandbox_command(tmp_path, ["latexmk", "main.tex"])
    separator = command.index("--")

    assert command[separator + 1 :] == ["/usr/bin/latexmk", "main.tex"]
    assert "--clearenv" in command
    assert "--unshare-net" in command
    assert "--unshare-pid" in command
    assert "--proc" not in command
    assert "--cap-drop" in command
    assert ["--bind", str(tmp_path), "/work"] == command[
        command.index("--bind") : command.index("--bind") + 3
    ]
    assert len([value for value in command if value == "--bind"]) == 1
    assert "main.tex" not in command[:separator]
    assert "--no-shell-escape" not in command


def test_tex_engine_keeps_its_real_path_and_public_symlink(tmp_path, monkeypatch):
    engine = "/usr/local/texlive/bin/x86_64-linux/pdftex"
    original_is_dir = sandbox.os.path.isdir
    monkeypatch.setenv("LATEX_BWRAP_PATH", "/usr/bin/bwrap")
    monkeypatch.setattr(
        sandbox, "_public_executable", lambda name: f"/usr/local/bin/{name}"
    )
    monkeypatch.setattr(
        sandbox.os.path,
        "realpath",
        lambda path: engine if path == "/usr/local/bin/pdflatex" else path,
    )
    monkeypatch.setattr(
        sandbox.os.path,
        "isdir",
        lambda path: path == os.path.dirname(engine) or original_is_dir(path),
    )

    command = sandbox.build_sandbox_command(tmp_path, ["latexmk", "main.tex"])
    mounts = [command[index : index + 3] for index in range(len(command) - 2)]

    assert ["--tmpfs", os.path.dirname(engine)] in [
        command[index : index + 2] for index in range(len(command) - 1)
    ]
    assert ["--ro-bind", engine, engine] in mounts
    assert ["--symlink", engine, "/usr/local/bin/pdflatex"] in mounts
    assert ["--ro-bind", engine, "/usr/local/bin/pdflatex"] not in mounts


def test_latexmk_launcher_helpers_are_bound(tmp_path, monkeypatch):
    monkeypatch.setenv("LATEX_BWRAP_PATH", "/usr/bin/bwrap")
    monkeypatch.setattr(sandbox, "_public_executable", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(sandbox.os.path, "realpath", lambda path: path)

    command = sandbox.build_sandbox_command(tmp_path, ["latexmk", "main.tex"])
    mounts = [command[index : index + 3] for index in range(len(command) - 2)]

    for name in ("env", "perl", "sh"):
        assert ["--ro-bind", f"/usr/bin/{name}", f"/usr/bin/{name}"] in mounts
    assert ["--ro-bind", "/usr/bin/python3", "/usr/bin/python3"] not in mounts
    assert ["--symlink", "usr/bin", "/bin"] in mounts


def test_ghostscript_wrapper_dependencies_are_bound(tmp_path, monkeypatch):
    monkeypatch.setenv("LATEX_BWRAP_PATH", "/usr/bin/bwrap")
    monkeypatch.setattr(sandbox, "_public_executable", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(sandbox.os.path, "realpath", lambda path: path)

    command = sandbox.build_sandbox_command(tmp_path, ["latexmk", "main.tex"])
    mounts = [command[index : index + 3] for index in range(len(command) - 2)]

    for name in ("ps2pdf", "ps2pdf14", "ps2pdfwr", "gs", "dirname", "basename"):
        assert ["--ro-bind", f"/usr/bin/{name}", f"/usr/bin/{name}"] in mounts


def test_context_lua_launcher_stubs_are_bound(tmp_path, monkeypatch):
    monkeypatch.setenv("LATEX_BWRAP_PATH", "/usr/bin/bwrap")
    monkeypatch.setattr(sandbox, "_public_executable", lambda name: f"/usr/bin/{name}")
    stub_targets = {
        "/usr/bin/context.lua": "/usr/share/texmf-dist/scripts/context/lua/context.lua",
        "/usr/bin/mtxrun.lua": "/usr/share/texmf-dist/scripts/context/lua/mtxrun.lua",
    }
    original_isfile = sandbox.os.path.isfile
    monkeypatch.setattr(
        sandbox.os.path,
        "isfile",
        lambda path: path in stub_targets or original_isfile(path),
    )
    monkeypatch.setattr(
        sandbox.os.path,
        "realpath",
        lambda path: stub_targets.get(path, path),
    )

    command = sandbox.build_sandbox_command(tmp_path, ["context", "main.tex"])
    mounts = [command[index : index + 3] for index in range(len(command) - 2)]

    for stub_path, real_path in stub_targets.items():
        assert ["--ro-bind", real_path, real_path] in mounts
        assert ["--symlink", real_path, stub_path] in mounts


def test_context_launcher_stays_in_real_tex_bin_directory(tmp_path, monkeypatch):
    engine_directory = "/usr/local/texlive/2026/bin/x86_64-linux"
    engine = engine_directory + "/luametatex"
    launcher = engine_directory + "/context"
    original_is_dir = sandbox.os.path.isdir
    original_is_file = sandbox.os.path.isfile
    real_stubs = {
        launcher
        + ".lua": "/usr/local/texlive/2026/texmf-dist/scripts/context/lua/context.lua",
        engine_directory
        + "/mtxrun.lua": "/usr/local/texlive/2026/texmf-dist/scripts/context/lua/mtxrun.lua",
    }
    monkeypatch.setenv("LATEX_BWRAP_PATH", "/usr/bin/bwrap")
    monkeypatch.setattr(
        sandbox, "_public_executable", lambda name: f"/usr/local/bin/{name}"
    )
    monkeypatch.setattr(
        sandbox.os.path,
        "isfile",
        lambda path: path in real_stubs or original_is_file(path),
    )
    monkeypatch.setattr(
        sandbox.os.path,
        "realpath",
        lambda path: (
            engine
            if path in ("/usr/local/bin/context", "/usr/local/bin/mtxrun")
            else real_stubs.get(path, path)
        ),
    )
    monkeypatch.setattr(
        sandbox.os.path,
        "isdir",
        lambda path: path == engine_directory or original_is_dir(path),
    )

    command = sandbox.build_sandbox_command(tmp_path, ["context", "main.tex"])
    separator = command.index("--")
    mounts = [command[index : index + 3] for index in range(len(command) - 2)]

    assert command[separator + 1 :] == [launcher, "main.tex"]
    assert ["--symlink", engine, "/usr/local/bin/context"] in mounts
    assert ["--symlink", engine, launcher] in mounts
    assert ["--tmpfs", engine_directory] in [
        command[index : index + 2] for index in range(len(command) - 1)
    ]
    for stub_path, script_path in real_stubs.items():
        assert ["--ro-bind", script_path, script_path] in mounts
        assert ["--symlink", script_path, stub_path] in mounts


def test_script_with_lua_companion_is_not_relocated(tmp_path, monkeypatch):
    script_directory = "/usr/local/texlive/texmf-dist/scripts/extractbb"
    script = script_directory + "/extractbb.pl"
    lua_companion = script_directory + "/extractbb.lua"
    original_is_file = sandbox.os.path.isfile
    monkeypatch.setenv("LATEX_BWRAP_PATH", "/usr/bin/bwrap")
    monkeypatch.setattr(
        sandbox, "_public_executable", lambda name: f"/usr/local/bin/{name}"
    )
    monkeypatch.setattr(
        sandbox.os.path,
        "realpath",
        lambda path: script if path == "/usr/local/bin/extractbb" else path,
    )
    monkeypatch.setattr(
        sandbox.os.path,
        "isfile",
        lambda path: path == lua_companion or original_is_file(path),
    )

    command = sandbox.build_sandbox_command(tmp_path, ["latexmk", "main.tex"])
    separator = command.index("--")

    assert command[separator + 1 :] == ["/usr/local/bin/latexmk", "main.tex"]
    assert "/usr/local/texlive/texmf-dist/scripts/extractbb/extractbb" not in command
    assert lua_companion not in command


def test_shell_helpers_are_only_exposed_for_shell_escape(tmp_path, monkeypatch):
    monkeypatch.setenv("LATEX_BWRAP_PATH", "/usr/bin/bwrap")
    monkeypatch.setattr(
        sandbox, "_public_executable", lambda command: f"/usr/bin/{command}"
    )

    normal = sandbox.build_sandbox_command(tmp_path, ["latexmk"])
    enabled = sandbox.build_sandbox_command(tmp_path, ["latexmk"], shell_escape=True)

    assert "/usr/bin/python3" not in normal
    assert "python" not in normal
    assert "/usr/bin/python3" in enabled
    assert "/usr/bin/pygmentize" in enabled
    assert "/usr/bin/curl" not in enabled


@pytest.mark.skipif(not BWRAP_AVAILABLE, reason="Bubblewrap is not installed")
@pytest.mark.skipif(
    not BWRAP_NAMESPACES_AVAILABLE,
    reason="Bubblewrap cannot create user namespaces in this environment",
)
def test_real_sandbox_hides_host_files_network_and_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("SANDBOX_TEST_SECRET", "must-not-leak")
    result = compiler.run_command(
        tmp_path,
        [
            "python3",
            "-c",
            (
                "import os, pathlib, socket; "
                "pathlib.Path('job-output').write_text('ok'); "
                "print('ENV_SECRET=' + os.getenv('SANDBOX_TEST_SECRET', '')); "
                "print('PROCFS_VISIBLE=' + str(pathlib.Path('/proc').exists())); "
                "\nfor filename in ['/etc/hostname', '/app/latex-on-http/pyproject.toml']:\n"
                "    try:\n"
                "        pathlib.Path(filename).read_text()\n"
                "        print('HOST_FILE_READ=YES')\n"
                "    except OSError:\n"
                "        print('HOST_FILE_READ=NO')\n"
                "try:\n"
                "    socket.create_connection(('127.0.0.1', 1), timeout=0.1)\n"
                "    print('NETWORK=YES')\n"
                "except OSError:\n"
                "    print('NETWORK=NO')"
            ),
        ],
        shell_escape=True,
    )

    assert result["return_code"] == 0, result["stdout"]
    assert result["stdout"].count("HOST_FILE_READ=NO") == 2
    assert "PROCFS_VISIBLE=False" in result["stdout"]
    assert "NETWORK=NO" in result["stdout"]
    assert "ENV_SECRET=\n" in result["stdout"]
    assert "must-not-leak" not in result["stdout"]
    assert (tmp_path / "job-output").read_text() == "ok"
