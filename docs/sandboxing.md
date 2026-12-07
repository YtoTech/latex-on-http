# Compilation sandboxing

Compilations use Bubblewrap by default. The complete Latexmk process tree runs with:

* only the current workspace mounted read/write at `/work`;
* TeX, fonts, shared libraries and minimal configuration mounted read-only;
* standard executable directories rebuilt from a curated list;
* private PID, IPC, UTS and network namespaces, with networking disabled;
* dropped capabilities and a scrubbed environment;
* process-group termination on compilation timeout.

## LuaTeX font-name cache

The Docker image builds the LuaOTFload font-name database once, under `/var/cache/latex-on-http/texmf-var`. Before each sandboxed compilation, the server copies its `luatex-cache` into the job-local `TEXMFVAR`. This avoids rescanning all installed fonts for every build while keeping cache updates private to the job. The image-owned template is not mounted into the sandbox, and no writable cache is shared between concurrent or successive jobs.

Rebuild the image after changing the installed fonts or TeX Live distribution so the template stays in sync. If the template is absent, compilation retains the previous behavior and LuaOTFload generates a job-local database on demand.

## Shell escape and `minted`

`minted` needs `options.compiler.shell_escape=true`. This exposes the curated shell, Python and Pygments entry points and enables TeX shell escape.

Unrestricted shell escape plus an interpreter permits arbitrary programs **inside the sandbox**; the filesystem, namespace and network restrictions remain the security boundary. Keep it disabled unless the document requires it.

## Executable allowlist

The executable allowlist covers conventional `/usr/bin`-style entry points. A minimal compiler-only image or per-job AppArmor policy is still recommended if execution of helper binaries elsewhere in the read-only runtime must also be prohibited.

## Runtime requirements

The image installs `bubblewrap` and `python3-pygments`. The host must allow Bubblewrap to create unprivileged user and mount namespaces.

Rootless Docker and rootless Podman are the intended deployment targets. The base Compose files use their normal runtime policies; any Bubblewrap-specific overrides belong in `docker-compose.rootless.yml`. A missing Bubblewrap executable returns HTTP 503 with `SANDBOX_UNAVAILABLE`; there is no automatic unsandboxed fallback.

Bubblewrap always creates a mount namespace and uses `pivot_root` to finish its private root. Docker's default seccomp profile does not allow `pivot_root`, including when `SYS_ADMIN` is present. The rootless override therefore loads `container/seccomp-bubblewrap.json`, which retains Docker's pinned deny-by-default baseline and adds only that one syscall. It does not use `seccomp=unconfined`, `privileged`, `systempaths=unconfined`, or `unmask=ALL`.

The sandbox deliberately does **not** mount procfs. Container runtimes mask parts of the outer `/proc`, which can cause `bwrap: Can't mount proc on /proc: Operation not permitted` in a nested PID namespace. TeX and the supported helpers do not need procfs, so omitting it avoids widening access to host namespace paths. The private PID namespace remains enabled for process-tree containment.

Latexmk requires `env`, Perl, and `/bin/sh` for its own process launching, including with TeX's `-no-shell-escape`. Those fixed launchers are always mounted, with the `/bin` to `usr/bin` symlink retained. Python, Pygments, and any extra configured helpers remain restricted to shell-escape jobs.

The Ghostscript conversion wrappers are shell scripts, so the curated tools include `ps2pdf → ps2pdf14 → ps2pdfwr → gs`, plus `dirname` for locating the next wrapper and `basename` for deriving default output filenames. This does not mount general coreutils, Curl, or `/usr/bin` wholesale.

The ConTeXt launchers are `luametatex` binaries that load their Lua machinery from stub files located in the directory of the invoked program (`context.lua`, then `mtxrun.lua`; in TeX Live these are symlinks from the bin directories into `texmf-dist/scripts`). Those non-executable stub files are bound next to the curated executables; without them the engine starts in plain TeX mode and fails with `startup error : no format file given, quitting`. When the launchers exist in TeX Live's real bin directory, commands are run through that directory's `context`/`mtxrun` aliases rather than the public `/usr/local/bin` aliases: ConTeXt also derives `SELFAUTOPARENT` from `argv[0]` to locate `texmfcnf.lua` and its complete TeX tree. Invoking through the public alias loses that root, producing resolver errors but no PDF and sometimes exit status zero.

Recreate the service after changing security or namespace configuration—rebuilding its image or running `docker compose restart` alone does not update an existing container's runtime settings:

```sh
docker compose up -d --build --force-recreate latex
```

If namespace creation is denied, check the host's user-namespace controls (including `kernel.unprivileged_userns_clone`, `user.max_user_namespaces`, and AppArmor restrictions) and ensure kernel user namespaces are enabled.

### Rootless Docker and Podman

If a rootless Docker or Podman host returns `No permissions to create a new namespace`, select the supplied rootless override in the repository's local `.env` (ignored by Git; see `.env.example`):

```dotenv
COMPOSE_FILE=docker-compose.yml:docker-compose.rootless.yml
```

Compose reads `.env` directly, so the usual commands use both files:

```sh
docker compose up -d --build --force-recreate latex
# Or: make dev
```

Use `:` to separate filenames on Linux/macOS, or the platform's `COMPOSE_PATH_SEPARATOR` elsewhere.

The override adds `SYS_ADMIN` to the API container **inside the rootless runtime's user namespace**. Per [Docker's rootless limitations](https://docs.docker.com/engine/security/rootless/troubleshoot/#known-limitations), such capabilities apply only within that user namespace and never to the host's initial user namespace; compilation children still run as UID/GID 65534 in their Bubblewrap sandbox with all capabilities dropped. Do not apply it to rootful Docker: it is a trade-off for nested rootless namespaces, not a general workaround, and does not require `privileged` or `seccomp=unconfined`.

`make -n test-docker-compose-up` shows the selected files.

For **trusted local development only**, disable isolation explicitly:

```sh
export LATEX_SANDBOX_BACKEND=none
```

## Configuration

Server-side configuration variables:

* `LATEX_BWRAP_PATH`: explicit Bubblewrap executable path;
* `LATEX_SANDBOX_EXTRA_COMMANDS`: additional commands for all jobs;
* `LATEX_SHELL_ESCAPE_EXTRA_COMMANDS`: additional commands only for shell-escape jobs;
* `LATEX_SANDBOX_READ_ONLY_PATHS`: space-separated replacement for the default read-only runtime paths;
* `MAX_PDF_SIZE` and `MAX_LOG_FILE_SIZE`: maximum generated file sizes returned by the service; in the standard Compose deployment both are passed through from `.env` (empty keeps the code defaults, 100 MiB / 10 MiB), and they are read at process start, so the service must be recreated after a change;
* `MAX_RESOURCE_SIZE` and `MAX_TOTAL_RESOURCE_SIZE`: maximum size in bytes of a single fetched resource (any resource type, including inline content and cache hits) and of all the fetched resources combined per build (defaults: 50 MiB per resource, 500 MiB combined). Passed through from `.env` like the limits above; a value of `0` disables a limit. Over-limit builds return `400 RESOURCE_FETCH_FAILURE` with `fetch_error.type` set to `resource_too_large` (with `size` and `max_size`) or `total_too_large` (with `total_size` and `max_total_size`), and the oversized data is never written to the workspace. URL bodies are streamed and the connection dropped at the cap, so an oversized remote file is rejected without being buffered in memory.

With `SENTRY_DSN` configured, recognized sandbox infrastructure failures are also reported to Sentry. This covers missing curated executables, missing ConTeXt launcher stubs, wrapper-process permission failures, and Bubblewrap startup failures, including requests that still return their normal 400 or 503 error response. Events have stable `sandbox.issue` and `sandbox.binary` tags, a stable fingerprint for grouping, the compiler, workspace ID, and a single recognized diagnostic line. Inherited Sentry/Flask request context is deliberately retained to show the use case that triggered the failure. It may include request parameters or submitted TeX/source data, and should follow your Sentry retention and redaction policy. Full compiler logs are not added as a separate attachment. Ordinary document errors such as missing `.tex` or `.sty` files do not generate these reports.

When `SENTRY_DSN` is not configured, reporting is disabled and compilation behavior is unchanged. A Sentry reporting failure is logged but never replaces the compiler result.

## Resource limits

Bubblewrap does not provide per-job CPU, memory, PID or disk quotas. Production deployments should add delegated cgroups or a separate per-job container runner for those controls.
