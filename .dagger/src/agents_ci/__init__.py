import asyncio
import json
import re
import tomllib
import uuid
from typing import Self

from dagger_clients.actionlint import actionlint
from dagger_clients.core import (
    Container,
    Directory,
    Platform,
    Secret,
    Service,
    Workspace,
    core,
)
from dagger_clients.datadog_static_analyzer import datadog_static_analyzer
from dagger_clients.opengrep import opengrep
from dagger_clients.renovate_config import renovate_config
from dagger_clients.socket_firewall import socket_firewall

from dagger import ExecError, QueryError, check, field, function, object_type

_EXCLUDE = [
    "**/.venv/**",
    "**/node_modules/**",
    "**/__pycache__/**",
    "**/.pytest_cache/**",
    "**/.env",
    "**/.env.*",
    "backend/static/**",
    "backend/data/**",
    "frontend/.next/**",
    "frontend/out/**",
    "frontend/coverage/**",
]


_MANIFESTS = [
    "pyproject.toml",
    "uv.lock",
    ".python-version",
    "backend/pyproject.toml",
    "cli/pyproject.toml",
]


_FRONTEND_BUILD_INPUTS = [
    "frontend/**",
    ".dockerignore",
    "dagger/socket-firewall/src/socket_firewall/checksums.sha256",
]


def _source(source: Directory, include: list[str]) -> Directory:
    return (
        source.filter(include=include, exclude=_EXCLUDE).as_workspace().directory("/")
    )


def _frontend_build_source(source: Directory) -> Directory:
    return _source(source, ["backend/Dockerfile", *_FRONTEND_BUILD_INPUTS])


def _production_source(source: Directory) -> Directory:
    return _source(
        source,
        [
            "backend/**",
            "pyproject.toml",
            "uv.lock",
            "cli/pyproject.toml",
            *_FRONTEND_BUILD_INPUTS,
        ],
    )


async def _image(source: Directory, stage: str) -> str:
    dockerfile = await source.file("backend/Dockerfile").contents()
    match = re.search(
        rf"^FROM (?:--platform=\S+ )?(\S+) AS {stage}$", dockerfile, re.MULTILINE
    )
    if match is None:
        raise ValueError(f"missing Dockerfile stage: {stage}")
    return match[1]


async def _uv_image(source: Directory) -> str:
    dockerfile = await source.file("backend/Dockerfile").contents()
    match = re.search(r"COPY --from=(ghcr.io/astral-sh/uv:\S+) /uv ", dockerfile)
    if match is None:
        raise ValueError("missing pinned uv image in backend/Dockerfile")
    return match[1]


async def _python_base(source: Directory) -> Container:
    version = (await source.file(".python-version").contents()).strip()
    return (
        core()
        .container()
        .from_(f"python:{version}-slim")
        .with_file(
            "/usr/local/bin/uv",
            core().container().from_(await _uv_image(source)).file("/uv"),
        )
        .with_env_variable("UV_PYTHON_DOWNLOADS", "never")
        .with_env_variable("UV_LINK_MODE", "copy")
        .with_workdir("/src")
        .with_directory("/src", _source(source, _MANIFESTS))
    )


async def _python(
    source: Directory, package: str, *, policy_run: str | None = None
) -> Container:
    ctr = await _python_base(source)
    if policy_run is not None:
        ctr = ctr.with_env_variable("SOCKET_CHECK_RUN", policy_run).with_env_variable(
            "UV_NO_CACHE", "1"
        )
    else:
        ctr = ctr.with_mounted_cache(
            "/root/.cache/uv", core().cache_volume("agents-uv")
        )
    args = ["uv", "sync", "--locked", "--dev", "--package", package]
    # Install third-party dependencies before copying source for stable dependency layers.
    ctr = socket_firewall().run(ctr, [*args, "--no-install-workspace"])
    paths = (
        ["cli/**"]
        if package == "safari-history-export"
        else ["backend/**", "scripts/**"]
    )
    ctr = ctr.with_directory("/src", _source(source, paths))
    return socket_firewall().run(ctr, args)


async def _frontend(source: Directory, *, policy_run: str | None = None) -> Container:
    ctr = (
        core()
        .container()
        .from_(await _image(source, "frontend"))
        .with_directory(
            "/opt/pnpm",
            core()
            .container()
            .from_(await _image(source, "pnpm"))
            .directory("/opt/pnpm"),
        )
        .with_env_variable("PATH", "/opt/pnpm:$PATH", expand=True)
        .with_env_variable("CI", "true")
        .with_workdir("/src/frontend")
        .with_directory(
            "/src",
            _source(
                source,
                [
                    "frontend/package.json",
                    "frontend/pnpm-lock.yaml",
                    "frontend/pnpm-workspace.yaml",
                ],
            ),
        )
    )
    if policy_run is not None:
        ctr = ctr.with_env_variable("SOCKET_CHECK_RUN", policy_run)
    else:
        ctr = ctr.with_mounted_cache("/pnpm/store", core().cache_volume("agents-pnpm"))
    ctr = socket_firewall().run(
        ctr, ["pnpm", "install", "--frozen-lockfile", "--store-dir", "/pnpm/store"]
    )
    return ctr.with_directory("/src", _source(source, ["frontend/**"]))


def _run_python(ctr: Container, package: str, args: list[str]) -> Container:
    return ctr.with_exec(["uv", "run", "--no-sync", "--package", package, *args])


# Dagger turns this class into a dataclass and generates its __init__.
@object_type
# no-dd-sa:python-best-practices/init-method-required
class AgentsCi:
    """Portable application checks, reports, images and release publishing."""

    source: Directory = field()
    policy_run: str = field()

    @classmethod
    async def create(cls, ws: Workspace) -> Self:
        source = (
            ws.directory(
                "/",
                include=[
                    "backend/**",
                    "cli/**",
                    "frontend/**",
                    "scripts/**",
                    ".github/**",
                    "infrastructure/*.tf",
                    ".dagger/src/**",
                    "dagger/*/src/**",
                    "dagger/*/tests/**",
                    "pyproject.toml",
                    "uv.lock",
                    ".python-version",
                    ".dockerignore",
                    ".semgrepignore",
                    "code-security.datadog.yaml",
                    "renovate.json",
                    "ruff.toml",
                    "**/.gitignore",
                    "**/.gitattributes",
                ],
                exclude=_EXCLUDE,
                gitignore=True,
            )
            .as_workspace()
            .directory("/")
        )
        return cls(source=source, policy_run=uuid.uuid4().hex)

    async def _python(self, package: str) -> Container:
        if package == "agents":
            await self.socket_python()
        else:
            await self.socket_cli()
        return await _python(self.source, package)

    async def _frontend(self) -> Container:
        await self.socket_frontend()
        return await _frontend(self.source)

    @function(cache="never")
    async def ci(
        self, ws: Workspace, checks: list[str] | None = None, parallel: int = 2
    ) -> Directory:
        """Run native checks once and export outcomes and security reports together."""
        if parallel < 1:
            raise ValueError("parallel must be positive")
        config = tomllib.loads(await ws.file("dagger.toml").contents())
        # Directory-backed discovery honors ignores when loading nested modules.
        snapshot = ws.directory(
            "/", exclude=config.get("ignore", []), gitignore=True
        ).as_workspace()
        artifacts = snapshot.artifacts().filter_types(["Check"])
        if checks is not None:
            available = await artifacts.dimension_keys("check")
            unknown = set(checks) - set(available)
            if unknown or not checks:
                raise ValueError(
                    f"invalid check selection: {checks}; available: {available}"
                )
            artifacts = artifacts.filter_dimension_keys("check", checks)
        items = await artifacts.items()
        if not items:
            raise ValueError("no checks discovered")
        semaphore = asyncio.Semaphore(parallel)

        async def run_check(uri: str) -> dict:
            async with semaphore:
                try:
                    [native_check] = (
                        await snapshot.artifacts().filter_uri(uri).as_checks()
                    )
                    completed = native_check.sync()
                    passed = await completed.pass_()
                    error = "" if passed else await completed.error().message()
                except (QueryError, ExecError) as failure:
                    passed, error = False, str(failure)
                return {"check": uri, "passed": passed, "error": error}

        uris = [await item.uri() for item in items]
        outcomes = await asyncio.gather(*(run_check(uri) for uri in uris))
        output = core().directory()
        reports = []
        # Resolve through the same workspace so checks and exports share scans.
        # Attempt both exports even when checks or the other scanner failed.
        for name in ("datadog", "opengrep"):
            try:
                report = snapshot.resolve(f"dag://?directory={name}-report").directory()
                report = await report.sync()
                status = int(await report.file("exit-code").contents())
                output = output.with_directory(name, report)
                reports.append({"scanner": name, "passed": status == 0, "error": ""})
            except (QueryError, ExecError, ValueError) as failure:
                reports.append(
                    {"scanner": name, "passed": False, "error": str(failure)}
                )
        passed = all(result["passed"] for result in [*outcomes, *reports])
        return output.with_new_file(
            "results.json",
            json.dumps({"checks": outcomes, "reports": reports}, indent=2),
        ).with_new_file("exit-code", "0\n" if passed else "1\n")

    @check
    @function
    async def actionlint(self) -> None:
        """Validate all GitHub Actions workflows and their embedded scripts."""
        await actionlint().check(_source(self.source, [".github/**"]))

    @check
    @function
    async def renovate_config(self) -> None:
        """Validate repository Renovate configuration with the pinned validator."""
        await renovate_config().check(_source(self.source, ["renovate.json"]))

    @check
    @function
    async def module_contracts(self) -> None:
        """Blocked installs and failed scans must preserve failure and report semantics."""
        await self._assert_policy_gates()
        await self._assert_frontend_build_context()
        base = core().container().from_("alpine:3.22").with_workdir("/work")
        fake_socket = _source(self.source, ["dagger/socket-firewall/tests/**"]).file(
            "dagger/socket-firewall/tests/fake-sfw.sh"
        )
        output = socket_firewall().run(
            base.with_env_variable("FIXTURE_VALUE", "a value with spaces; $literal"),
            ["sh", "-c", 'printf "%s" "$FIXTURE_VALUE" > artifact'],
            binary=fake_socket,
        )
        assert (
            await output.file("/work/artifact").contents()
            == "a value with spaces; $literal"
        )
        try:
            await (
                socket_firewall()
                .run(
                    base.with_env_variable("SOCKET_FIXTURE_BLOCK", "1"),
                    ["true"],
                    binary=fake_socket,
                )
                .sync()
            )
        except (QueryError, ExecError) as error:
            if "29" not in str(error):
                raise
        else:
            raise AssertionError("blocked package installation succeeded")

        fake_analyzer = _source(
            self.source, ["dagger/datadog-static-analyzer/tests/**"]
        ).file("dagger/datadog-static-analyzer/tests/fake-analyzer.sh")
        analyzer = base.with_file(
            "/usr/local/bin/datadog-static-analyzer", fake_analyzer, permissions=0o755
        )
        source = core().directory().with_new_file("example.py", "print('fixture')\n")
        clean = datadog_static_analyzer().scan(source, container=analyzer)
        await clean.assert_passed()
        failed = datadog_static_analyzer().scan(
            source, container=analyzer.with_env_variable("SCAN_FIXTURE_EXIT", "1")
        )
        assert '"version":"2.1.0"' in await failed.sarif().contents()
        assert await failed.exit_code() == 1
        try:
            await failed.assert_passed()
        except (QueryError, ExecError) as error:
            # Errors crossing a Python module boundary are reported as its exec's
            # status (2); the result object's original analyzer status remains 1.
            if "exit" not in str(error):
                raise
        else:
            raise AssertionError("scan policy failure was swallowed")
        crashed = datadog_static_analyzer().scan(
            source, container=analyzer.with_env_variable("SCAN_FIXTURE_CRASH", "1")
        )
        assert await crashed.exit_code() == 2
        try:
            await crashed.sarif().contents()
        except QueryError as error:
            assert "results.sarif" in str(error)
        else:
            raise AssertionError("scanner crash fabricated a report")

        lint_source = (
            core()
            .directory()
            .with_new_file(
                ".github/workflows/check.yml", "name: fixture\non: push\njobs: {}\n"
            )
        )
        fake_linter = self.source.file("dagger/actionlint/tests/fake-actionlint.sh")
        linter = base.with_file(
            "/usr/local/bin/actionlint", fake_linter, permissions=0o755
        )
        await actionlint().check(lint_source, container=linter)
        try:
            await actionlint().check(
                lint_source,
                container=linter.with_env_variable("LINT_FIXTURE_EXIT", "1"),
            )
        except (QueryError, ExecError) as error:
            assert "exit" in str(error)
        else:
            raise AssertionError("invalid workflow passed actionlint")

        fake_validator = self.source.file(
            "dagger/renovate-config/tests/fake-validator.sh"
        )
        validator = base.with_file(
            "/usr/local/bin/renovate-config-validator",
            fake_validator,
            permissions=0o755,
        )
        config_source = core().directory().with_new_file("renovate.json", "{}")
        await renovate_config().check(config_source, container=validator)
        try:
            await renovate_config().check(
                config_source,
                container=validator.with_env_variable("VALIDATOR_FIXTURE_EXIT", "1"),
            )
        except (QueryError, ExecError) as error:
            assert "exit" in str(error)
        else:
            raise AssertionError("invalid Renovate configuration passed validation")

        fake_opengrep = self.source.file("dagger/opengrep/tests/fake-opengrep.sh")
        scanner = base.with_file(
            "/usr/local/bin/opengrep", fake_opengrep, permissions=0o755
        )
        await opengrep().scan(source, container=scanner).assert_passed()
        suppressed_scan = opengrep().scan(
            source, container=scanner.with_env_variable("SCAN_FIXTURE_SUPPRESSED", "1")
        )
        assert await suppressed_scan.exit_code() == 1
        assert await suppressed_scan.policy_exit_code() == 0
        await suppressed_scan.assert_passed()
        suppressed_error = opengrep().scan(
            source,
            container=scanner.with_env_variable(
                "SCAN_FIXTURE_SUPPRESSED", "1"
            ).with_env_variable("SCAN_FIXTURE_EXIT", "2"),
        )
        assert await suppressed_error.policy_exit_code() == 2
        for status in (1, 2):
            failed_scan = opengrep().scan(
                source,
                container=scanner.with_env_variable("SCAN_FIXTURE_EXIT", str(status)),
            )
            assert await failed_scan.exit_code() == status
            assert '"version":"2.1.0"' in await failed_scan.sarif().contents()
            try:
                await failed_scan.assert_passed()
            except (QueryError, ExecError) as error:
                assert "exit" in str(error)
            else:
                raise AssertionError(f"OpenGrep exit {status} was swallowed")
        crashed_scan = opengrep().scan(
            source, container=scanner.with_env_variable("SCAN_FIXTURE_CRASH", "1")
        )
        assert await crashed_scan.exit_code() == 2
        try:
            await crashed_scan.sarif().contents()
        except QueryError as error:
            assert "results.sarif" in str(error)
        else:
            raise AssertionError("OpenGrep crash fabricated a report")

    async def _assert_frontend_build_context(self) -> None:
        source = (
            core()
            .directory()
            .with_new_file("backend/Dockerfile", "FROM scratch")
            .with_new_file("backend/main.py", "original backend")
            .with_new_file("frontend/app/page.tsx", "original frontend")
        )
        backend_edit = source.with_new_file("backend/main.py", "edited backend")
        frontend_edit = source.with_new_file("frontend/app/page.tsx", "edited frontend")
        original, after_backend_edit, after_frontend_edit = await asyncio.gather(
            _frontend_build_source(source).digest(),
            _frontend_build_source(backend_edit).digest(),
            _frontend_build_source(frontend_edit).digest(),
        )
        assert original == after_backend_edit
        assert original != after_frontend_edit

    async def _assert_policy_gates(self) -> None:
        """A newly blocked policy must stop even an otherwise cached workload."""

        class PolicyBlockedError(Exception):
            pass

        class Blocked(AgentsCi):
            async def socket_python(self) -> None:
                raise PolicyBlockedError("python")

            async def socket_cli(self) -> None:
                raise PolicyBlockedError("cli")

            async def socket_frontend(self) -> None:
                raise PolicyBlockedError("frontend")

        class FrontendBlocked(Blocked):
            async def socket_python(self) -> None:
                pass

        # Empty source makes any attempt to construct an application workload fail
        # differently, so a missing dependency gate cannot silently pass this test.
        blocked = Blocked(source=core().directory(), policy_run="fixture")
        frontend_blocked = FrontendBlocked(
            source=core().directory(), policy_run="fixture"
        )
        for operation, expected in [
            (blocked.backend_test, "python"),
            (blocked.cli_test, "cli"),
            (blocked.frontend_lint, "frontend"),
            (blocked.frontend_test, "frontend"),
            (blocked.frontend_dist, "frontend"),
            (blocked.image, "python"),
            (frontend_blocked.image, "frontend"),
            (blocked.smoke, "python"),
        ]:
            try:
                await operation()
            except PolicyBlockedError as error:
                assert str(error) == expected
            else:
                raise AssertionError("workload bypassed its Socket policy gate")

    @check
    @function
    async def socket_pins(self) -> None:
        """Production Dockerfile and reusable module must use identical verified tools."""
        source = _source(
            self.source,
            [
                "backend/Dockerfile",
                "dagger/socket-firewall/src/socket_firewall/__init__.py",
                "dagger/socket-firewall/src/socket_firewall/checksums.sha256",
            ],
        )
        dockerfile = await source.file("backend/Dockerfile").contents()
        module = await source.file(
            "dagger/socket-firewall/src/socket_firewall/__init__.py"
        ).contents()
        version = re.search(r'VERSION = "([^"]+)"', module)
        assert version is not None
        assert dockerfile.count(f"/download/{version[1]}/") == 2
        checksums = await source.file(
            "dagger/socket-firewall/src/socket_firewall/checksums.sha256"
        ).contents()
        assert checksums.count(f"# version={version[1]} ") == 2

    @function
    def postgres(self, database: str = "agents") -> Service:
        """A disposable database matching the application's PostgreSQL major."""
        return (
            core()
            .container()
            .from_("postgres:17-alpine")
            .with_env_variable("POSTGRES_USER", "agents")
            .with_env_variable("POSTGRES_PASSWORD", "agents")
            .with_env_variable("POSTGRES_DB", database)
            .with_exposed_port(5432)
            .as_service(use_entrypoint=True)
        )

    @check
    @function
    async def backend_test(self) -> None:
        ctr = (
            (await self._python("agents"))
            .with_service_binding("postgres", self.postgres())
            .with_env_variable(
                "TEST_DATABASE_URL",
                "postgresql://agents:agents@postgres:5432/agents",
            )
        )
        await _run_python(ctr, "agents", ["pytest", "backend"]).stdout()

    @check
    @function
    async def cli_test(self) -> None:
        await _run_python(
            await self._python("safari-history-export"),
            "safari-history-export",
            ["pytest", "cli"],
        ).stdout()

    @check
    @function
    async def frontend_lint(self) -> None:
        await (await self._frontend()).with_exec(["pnpm", "run", "lint"]).stdout()

    @check
    @function
    async def frontend_test(self) -> None:
        await (await self._frontend()).with_exec(["pnpm", "run", "test"]).stdout()

    async def _frontend_export(self) -> Container:
        await self.socket_frontend()
        return _frontend_build_source(self.source).docker_build(
            dockerfile="backend/Dockerfile", target="frontend"
        )

    @function
    async def frontend_dist(self) -> Directory:
        """The static export served by the app, without source maps."""
        return (
            (await self._frontend_export())
            .directory("/src/out")
            .filter(exclude=["**/*.map"])
        )

    @function
    async def frontend_release_assets(self) -> Directory:
        """Export the exact frontend release build and its locked Sentry CLI."""
        frontend = await self._frontend_export()
        cli_path = (
            await frontend.with_exec(
                ["node", "-p", "require('@sentry/cli').SentryCli.getPath()"]
            ).stdout()
        ).strip()
        return (
            core()
            .directory()
            .with_directory("out", frontend.directory("/src/out"))
            .with_file("sentry-cli", frontend.file(cli_path), permissions=0o755)
        )

    @check
    @function
    async def frontend_build(self) -> None:
        await (await self.frontend_dist()).sync()

    @check
    @function(cache="never")
    async def socket_python(self) -> None:
        """Recheck Python downloads with an empty cache and a unique execution key."""
        await (
            await _python(self.source, "agents", policy_run=self.policy_run)
        ).stdout()

    @check
    @function(cache="never")
    async def socket_cli(self) -> None:
        """Also exercise the CLI's package and isolated build dependencies."""
        await (
            await _python(
                self.source, "safari-history-export", policy_run=self.policy_run
            )
        ).stdout()

    @check
    @function(cache="never")
    async def socket_frontend(self) -> None:
        """Recheck Node downloads without a package-store cache mount."""
        await (await _frontend(self.source, policy_run=self.policy_run)).stdout()

    @check
    @function
    async def datadog(self) -> None:
        """Apply the same Datadog policy locally and in CI."""
        report = await self.datadog_report()
        if int(await report.file("exit-code").contents()):
            raise RuntimeError(await report.file("scan.log").contents())

    @check
    @function(cache="session")
    async def opengrep(self) -> None:
        """Fail on active findings or scanner errors, honoring explicit suppressions."""
        report = await self.opengrep_report()
        if int(await report.file("exit-code").contents()):
            raise RuntimeError(await report.file("scan.log").contents())

    @function
    async def datadog_report(self, source: Directory | None = None) -> Directory:
        """Export SARIF and exit-code together, including when findings fail policy."""
        if source is None:
            source = _source(
                self.source,
                [
                    "backend/**",
                    "cli/**",
                    "frontend/**",
                    "scripts/**",
                    "infrastructure/*.tf",
                    ".github/**",
                    "*.yaml",
                    "*.toml",
                    ".gitignore",
                    "**/.gitignore",
                    ".dagger/src/**",
                    "dagger/*/src/**",
                ],
            )
        result = datadog_static_analyzer().scan(source)
        # Force report validation before returning an exportable directory.
        report = result.sarif()
        parsed = json.loads(await report.contents())
        if parsed.get("version") != "2.1.0" or not isinstance(parsed.get("runs"), list):
            raise ValueError("Datadog did not produce valid SARIF")
        # Match our OpenGrep integration: GitHub can surface in-source suppressed
        # SARIF findings as alerts. Keep the analyzer's original status and logs.
        for run in parsed["runs"]:
            run["results"] = [
                result
                for result in run.get("results", [])
                if not result.get("suppressions")
            ]
        return (
            core()
            .directory()
            .with_new_file("results.sarif", json.dumps(parsed))
            .with_new_file("exit-code", str(await result.exit_code()))
            .with_new_file("scan.log", await result.logs())
        )

    @function(cache="session")
    async def opengrep_report(self, source: Directory | None = None) -> Directory:
        """Export portable OpenGrep findings before enforcing scan policy."""
        result = opengrep().scan(source if source is not None else self.source)
        parsed = json.loads(await result.sarif().contents())
        if parsed.get("version") != "2.1.0" or not isinstance(parsed.get("runs"), list):
            raise ValueError("OpenGrep did not produce valid SARIF")
        # GitHub's SARIF ingestion surfaces suppressed results as alerts.
        for run in parsed["runs"]:
            run["results"] = [
                result
                for result in run.get("results", [])
                if not result.get("suppressions")
            ]
        return (
            core()
            .directory()
            .with_new_file("results.sarif", json.dumps(parsed))
            .with_new_file("exit-code", str(await result.policy_exit_code()))
            .with_new_file("raw-exit-code", str(await result.exit_code()))
            .with_new_file("scan.log", await result.logs())
        )

    async def _release_image(
        self, platform: str, frontend: Directory | None = None
    ) -> Container:
        if platform not in ("linux/amd64", "linux/arm64"):
            raise ValueError(f"unsupported release platform: {platform}")
        await self.socket_python()
        if frontend is None:
            frontend = await self.frontend_dist()
        else:
            await self.socket_frontend()
            frontend = frontend.filter(exclude=["**/*.map"])
        return (
            _production_source(self.source)
            .docker_build(
                dockerfile="backend/Dockerfile",
                target="runtime",
                platform=Platform(platform),
            )
            .with_directory("/app/static", frontend)
        )

    @function
    async def image(self, platform: str = "linux/amd64") -> Container:
        """Build the authoritative production Dockerfile with protected installs."""
        return await self._release_image(platform)

    @check
    @function
    async def image_amd64(self) -> None:
        await (await self.image("linux/amd64")).sync()

    @check
    @function
    async def image_arm64(self) -> None:
        await (await self.image("linux/arm64")).sync()

    @check
    @function
    async def smoke(self) -> None:
        """Run migrations and all frontend/API/CLI seams against the release image."""
        # A distinct service definition keeps destructive pytest fixtures isolated.
        db = self.postgres(database="smoke")
        image = await self.image(
            "linux/arm64"
            if str(await core().default_platform()).startswith("linux/arm64")
            else "linux/amd64"
        )
        assert not await image.directory("/app/static").glob("**/*.map"), (
            "release image serves frontend source maps"
        )
        configured = (
            image.with_service_binding("postgres", db)
            .with_env_variable(
                "DATABASE_URL", "postgresql://agents:agents@postgres:5432/smoke"
            )
            .with_env_variable("GOOGLE_CLIENT_ID", "smoke-test")
            .with_env_variable("GOOGLE_CLIENT_SECRET", "smoke-test")
            .with_env_variable("ALLOWED_EMAILS", "smoke@example.com")
            .with_env_variable("SENTRY_ENVIRONMENT", "ci")
        )
        await configured.with_exec(
            [
                "/app/.venv/bin/alembic",
                "-c",
                "/app/alembic.ini",
                "upgrade",
                "head",
            ]
        ).sync()
        app = configured.with_exposed_port(8080).as_service(use_entrypoint=True)
        client = (
            (await self._python("safari-history-export"))
            .with_directory("/src", _source(self.source, ["scripts/**"]))
            .with_env_variable("UV_NO_SYNC", "1")
            .with_env_variable("SMOKE_REQUIRE_ALL", "1")
            .with_service_binding("app", app)
        )
        await client.with_exec(
            ["python", "scripts/smoke_test.py", "http://app:8080"]
        ).stdout()

    @function(cache="never")
    async def publish(
        self,
        address: str,
        registry: str,
        password: Secret,
        username: str = "AWS",
        frontend: Directory | None = None,
        sentry_release: str = "",
    ) -> str:
        """Publish both release architectures and return the manifest digest address."""
        images = [
            await self._release_image(platform, frontend)
            for platform in ("linux/amd64", "linux/arm64")
        ]
        if sentry_release:
            images = [
                image.with_env_variable("SENTRY_RELEASE", sentry_release)
                for image in images
            ]
        return (
            await core()
            .container()
            .with_registry_auth(registry, username, password)
            .publish(
                address,
                platform_variants=images,
            )
        )
