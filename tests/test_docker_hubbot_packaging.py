"""Contracts for the HubBot Rust+Bun Docker packaging."""

from __future__ import annotations

import os
import stat
import subprocess
import unittest
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
DOCKERIGNORE = REPO_ROOT / ".dockerignore"
DOCKERFILE = REPO_ROOT / "Dockerfile"
ENTRYPOINT = REPO_ROOT / "scripts" / "docker-entrypoint.sh"
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "docker-publish.yml"


class DockerIgnoreTests(unittest.TestCase):
    def test_entrypoint_included_and_rust_target_excluded(self) -> None:
        lines = DOCKERIGNORE.read_text(encoding="utf-8").splitlines()
        install_index = lines.index("!scripts/install.ps1")
        self.assertEqual(lines[install_index + 1], "!scripts/docker-entrypoint.sh")
        self.assertIn("services/hubbot-rust/target", lines)


class DockerfileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.source = DOCKERFILE.read_text(encoding="utf-8")

    def test_rust_builder_is_pinned_and_builds_peers_hubbot(self) -> None:
        self.assertIn("FROM rust:1.97.1-slim-bookworm AS rust-builder", self.source)
        self.assertIn("COPY services/hubbot-rust/ /build/", self.source)
        self.assertIn("cargo build --release --locked -p peers-hubbot", self.source)
        self.assertIn("gcc libc6-dev", self.source)
        self.assertNotIn("libssl-dev", self.source)

    def test_runtime_copies_binary_and_entrypoint(self) -> None:
        self.assertIn("COPY --from=rust-builder /app/bin/peers-hubbot /app/bin/peers-hubbot", self.source)
        self.assertIn("COPY scripts/docker-entrypoint.sh /app/scripts/docker-entrypoint.sh", self.source)
        self.assertIn("chmod +x /app/scripts/docker-entrypoint.sh", self.source)
        self.assertIn("ca-certificates", self.source)
        self.assertIn('ENTRYPOINT ["/app/scripts/docker-entrypoint.sh"]', self.source)
        self.assertIn('CMD ["bun", "broker.remote-hub.ts"]', self.source)

    def test_existing_runtime_files_still_ship(self) -> None:
        lines = self.source.splitlines()
        copy_line = next(line for line in lines if line.startswith("COPY VERSION "))
        for filename in (
            "broker.remote-hub.ts",
            "hubbot_auth.ts",
            "hubbot_shared.ts",
            "hubbot_ops.ts",
            "hubbot_skills.ts",
            "hubbot_routines.ts",
            "dashboard.html",
        ):
            self.assertIn(filename, copy_line)
        # 3A-2b final cutover: the legacy TS engine must not ship in the image.
        self.assertNotIn("hubbot_engine.ts", copy_line)
        self.assertNotIn("hubbot_engine.ts", self.source)
        self.assertNotIn("hubbot_engine", self.source)
        self.assertIn("COPY broker /app/broker", self.source)


class EntrypointTests(unittest.TestCase):
    def test_shell_syntax_is_valid(self) -> None:
        subprocess.run(["sh", "-n", str(ENTRYPOINT)], check=True)

    def test_entrypoint_is_executable(self) -> None:
        mode = ENTRYPOINT.stat().st_mode
        self.assertTrue(mode & stat.S_IXUSR, "docker-entrypoint.sh must be executable")

    def test_opt_out_passthrough_execs_command(self) -> None:
        env = os.environ.copy()
        for name in ("HUBBOT_RUNTIME", "HUBBOT_RUST_URL"):
            env.pop(name, None)
        env["HUBBOT_AUTO_START_RUST"] = "0"
        proc = subprocess.run(
            [str(ENTRYPOINT), "/bin/sh", "-c", "printf '%s' passthrough-ok"],
            cwd=REPO_ROOT,
            env=env,
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout, "passthrough-ok")
        self.assertEqual(proc.stderr, "")

    def test_default_starts_rust_sidecar(self) -> None:
        # 3A-2b final cutover: with no explicit opt-out the entrypoint starts the
        # Rust sidecar by default whenever the sidecar URL is unset/loopback.
        source = ENTRYPOINT.read_text(encoding="utf-8")
        self.assertIn('auto_start_rust=$(printf \'%s\' "${HUBBOT_AUTO_START_RUST:-1}"', source)
        self.assertIn('[ "$auto_start_rust" != "0" ]', source)
        self.assertIn('is_loopback_rust_url "${HUBBOT_RUST_URL:-}"', source)
        # The deprecated HUBBOT_RUNTIME gate must no longer control startup.
        self.assertNotIn('runtime=$(printf', source)
        # Even with a missing sidecar binary the app command still runs (the
        # background launch failure must never block the foreground app).
        env = os.environ.copy()
        for name in ("HUBBOT_RUNTIME", "HUBBOT_AUTO_START_RUST", "HUBBOT_RUST_URL"):
            env.pop(name, None)
        proc = subprocess.run(
            [str(ENTRYPOINT), "/bin/sh", "-c", "printf '%s' app-still-runs"],
            cwd=REPO_ROOT,
            env=env,
            capture_output=True,
            text=True,
            check=False,
            timeout=15,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout, "app-still-runs")

    def test_sidecar_wiring_is_present(self) -> None:
        source = ENTRYPOINT.read_text(encoding="utf-8")
        self.assertTrue(source.startswith("#!/bin/sh\nset -eu\n"))
        self.assertIn("/app/bin/peers-hubbot &", source)
        self.assertIn("trap on_term TERM", source)
        self.assertIn("trap on_int INT", source)
        self.assertIn('exec "$@"', source)


class DockerPublishWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
        cls.jobs = cls.workflow["jobs"]

    def test_yaml_parses_and_required_jobs_exist(self) -> None:
        self.assertIsInstance(self.workflow, dict)
        self.assertIn("build-by-digest", self.jobs)
        self.assertIn("merge-manifests", self.jobs)

    def test_native_multi_arch_matrix_builds_by_digest(self) -> None:
        build = self.jobs["build-by-digest"]
        self.assertEqual(build["timeout-minutes"], 30)
        include = build["strategy"]["matrix"]["include"]
        by_platform = {entry["platform"]: entry for entry in include}
        self.assertEqual(by_platform["linux/amd64"]["runner"], "ubuntu-24.04")
        self.assertEqual(by_platform["linux/amd64"]["arch"], "amd64")
        self.assertEqual(by_platform["linux/arm64"]["runner"], "ubuntu-24.04-arm")
        self.assertEqual(by_platform["linux/arm64"]["arch"], "arm64")

        steps = build["steps"]
        self.assertNotIn("docker/setup-qemu-action", {str(step.get("uses", "")).split("@")[0] for step in steps})
        build_step = next(step for step in steps if str(step.get("uses", "")).startswith("docker/build-push-action@"))
        self.assertEqual(build_step["with"]["platforms"], "${{ matrix.platform }}")
        outputs = build_step["with"]["outputs"]
        self.assertIn("push-by-digest=true", outputs)
        self.assertIn("name-canonical=true", outputs)
        self.assertEqual(build_step["with"]["cache-from"], "type=gha,scope=docker-${{ matrix.arch }}")
        self.assertEqual(build_step["with"]["cache-to"], "type=gha,mode=max,scope=docker-${{ matrix.arch }}")

        upload_step = next(step for step in steps if str(step.get("uses", "")).startswith("actions/upload-artifact@"))
        self.assertEqual(upload_step["with"]["name"], "digests-${{ matrix.arch }}")
        export_step = next(step for step in steps if step.get("name") == "Export digest")
        self.assertIn("${digest#sha256:}", export_step["run"])

    def test_merge_manifests_uses_all_metadata_tags(self) -> None:
        merge = self.jobs["merge-manifests"]
        self.assertEqual(merge["needs"], "build-by-digest")
        merge_run_blocks = "\n".join(str(step.get("run", "")) for step in merge["steps"])
        self.assertIn("docker buildx imagetools create", merge_run_blocks)
        self.assertIn('"$IMAGE@sha256:$digest_file"', merge_run_blocks)

        metadata_tag_blocks = []
        for job in self.jobs.values():
            for step in job.get("steps", []):
                if str(step.get("uses", "")).startswith("docker/metadata-action@"):
                    metadata_tag_blocks.append(str(step.get("with", {}).get("tags", "")))
        metadata_tags = "\n".join(metadata_tag_blocks)
        self.assertIn("type=raw,value=latest", metadata_tags)
        self.assertIn("type=semver,pattern={{version}}", metadata_tags)
        self.assertIn("type=semver,pattern={{major}}.{{minor}}", metadata_tags)
        self.assertIn("type=sha,prefix=sha-", metadata_tags)


if __name__ == "__main__":
    unittest.main()
