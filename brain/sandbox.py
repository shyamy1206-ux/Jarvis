"""Milestone 24: Safe, isolated Python calculation & charting sandbox with 3-retry self-healing."""

from __future__ import annotations

import ast
import logging
import shutil
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path
from typing import Any, Callable

logger = logging.getLogger(__name__)

ALLOWED_IMPORTS: frozenset[str] = frozenset(
    {
        "math",
        "statistics",
        "json",
        "csv",
        "datetime",
        "numpy",
        "matplotlib",
        "build123d",
    }
)
FORBIDDEN_IMPORTS: frozenset[str] = frozenset(
    {
        "os",
        "sys",
        "subprocess",
        "shutil",
        "socket",
        "requests",
        "httpx",
        "urllib",
        "pathlib",
        "ctypes",
        "multiprocessing",
        "threading",
        "importlib",
        "builtins",
        "pickle",
        "glob",
        "tempfile",
    }
)
FORBIDDEN_CALLS: frozenset[str] = frozenset({"eval", "exec", "compile", "__import__", "input"})
PATH_SENSITIVE_CALLS: frozenset[str] = frozenset(
    {
        "open",
        "export_stl",
        "export_step",
        "export_gltf",
        "export_brep",
        "export_obj",
        "export_dxf",
        "export_svg",
    }
)
MAX_RETRIES = 3
DEFAULT_TIMEOUT_S = 15.0
MAX_TIMEOUT_S = 90.0


def _is_unsafe_sandbox_path(raw_path: str) -> bool:
    """Return True if a literal path attempts traversal or writes outside the sandbox folder."""
    if not raw_path:
        return False
    if "\x00" in raw_path:
        return True
    if ".." in raw_path or raw_path.startswith(("/", "\\")):
        return True
    if len(raw_path) >= 2 and raw_path[0].isalpha() and raw_path[1] == ":":
        return True
    return False


def validate_script_ast(code: str) -> tuple[bool, str | None]:
    """Statically validate Python script via AST allowlist BEFORE execution."""
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return False, f"SyntaxError: {exc.msg} (line {exc.lineno})"

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                if root in FORBIDDEN_IMPORTS or root not in ALLOWED_IMPORTS:
                    return False, f"Forbidden import blocked: '{root}'."
        elif isinstance(node, ast.ImportFrom):
            mod = (node.module or "").split(".")[0]
            if not mod or mod in FORBIDDEN_IMPORTS or mod not in ALLOWED_IMPORTS:
                return False, f"Forbidden import blocked: '{mod}'."
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in FORBIDDEN_CALLS:
                return False, f"Forbidden call blocked: '{node.func.id}()'."
            if isinstance(node.func, ast.Name) and node.func.id in PATH_SENSITIVE_CALLS:
                candidates: list[ast.expr] = list(node.args) + [kw.value for kw in node.keywords]
                for arg in candidates:
                    if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                        raw_path = arg.value
                        if _is_unsafe_sandbox_path(raw_path):
                            return False, f"Forbidden file path outside sandbox: '{raw_path}'."
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            val = node.value
            if ".." in val and ("/" in val or "\\" in val):
                return False, f"Forbidden path traversal literal inside script: '{val}'."

    return True, None


def _is_docker_available() -> bool:
    if shutil.which("docker") is None:
        return False
    try:
        res = subprocess.run(["docker", "info"], capture_output=True, timeout=3)
        return res.returncode == 0
    except Exception:  # noqa: BLE001
        return False


def _resolve_shared_input(shared_dir: Path, input_filename: str) -> Path:
    base = shared_dir.resolve()
    candidate = (base / input_filename).resolve()
    if candidate == base or base not in candidate.parents:
        raise ValueError(f"Input file '{input_filename}' escapes JARVIS_SHARED_DIR.")
    if not candidate.is_file():
        raise FileNotFoundError(f"Input file '{input_filename}' not found in JARVIS_SHARED_DIR.")
    return candidate


class CodeSandbox:
    """Executes math/charting Python scripts inside Docker (preferred) or AST-guarded subprocess."""

    def __init__(
        self,
        *,
        shared_dir: str | Path = "data/shared",
        timeout_seconds: float = DEFAULT_TIMEOUT_S,
        prefer_docker: bool = True,
        max_retries: int = MAX_RETRIES,
        code_generator_fn: Callable[[str, str | None, str | None], str] | None = None,
    ) -> None:
        self.shared_dir = Path(shared_dir)
        self.charts_dir = self.shared_dir / "charts"
        self.timeout_seconds = min(float(timeout_seconds), MAX_TIMEOUT_S)
        self.prefer_docker = prefer_docker
        self.max_retries = max(1, min(int(max_retries), MAX_RETRIES))
        self._code_generator_fn = code_generator_fn

    def execute_script(
        self,
        code: str,
        *,
        input_filename: str | None = None,
        use_docker: bool | None = None,
        collect_dir: str | Path | None = None,
        collect_extensions: tuple[str, ...] | None = None,
        prefix_collected_names: bool = True,
        timeout_seconds: float | None = None,
    ) -> dict[str, Any]:
        """Validate AST and run script in isolated temp folder; copy generated artifacts out safely."""
        ok, err = validate_script_ast(code)
        if not ok:
            return {
                "ok": False,
                "blocked": True,
                "runner": "ast_guard",
                "stdout": "",
                "stderr": err or "Blocked by sandbox AST policy.",
                "chart_paths": [],
                "collected_files": [],
            }

        self.charts_dir.mkdir(parents=True, exist_ok=True)
        resolved_collect_dir: Path | None = None
        if collect_dir is not None:
            resolved_collect_dir = Path(collect_dir).resolve()
            resolved_collect_dir.mkdir(parents=True, exist_ok=True)
        normalized_exts = tuple(ext.lower() for ext in (collect_extensions or ()))
        effective_timeout = (
            self.timeout_seconds
            if timeout_seconds is None
            else min(max(float(timeout_seconds), 1.0), MAX_TIMEOUT_S)
        )

        tmp_root = Path(tempfile.mkdtemp(prefix="jarvis_sandbox_"))
        try:
            if input_filename:
                src = _resolve_shared_input(self.shared_dir, input_filename)
                dst = tmp_root / src.name
                shutil.copy2(src, dst)

            script_path = tmp_root / "task.py"
            script_path.write_text(code, encoding="utf-8")

            docker_enabled = (self.prefer_docker and _is_docker_available()) if use_docker is None else bool(use_docker)
            if docker_enabled:
                cmd = [
                    "docker", "run", "--rm",
                    "--network=none",
                    "--read-only",
                    "--cpus=1",
                    "--memory=256m",
                    "-v", f"{tmp_root}:/work:rw",
                    "-w", "/work",
                    "python:3.12-slim",
                    "python", "task.py",
                ]
                runner = "docker"
            else:
                cmd = [sys.executable, "-I", str(script_path)]
                runner = "subprocess_isolated"

            proc = subprocess.run(
                cmd,
                cwd=str(tmp_root),
                capture_output=True,
                text=True,
                timeout=effective_timeout,
            )

            saved_charts: list[str] = []
            for png in sorted(tmp_root.glob("*.png")):
                dest_name = f"{uuid.uuid4().hex[:8]}_{png.name}"
                dest = self.charts_dir / dest_name
                shutil.copy2(png, dest)
                saved_charts.append(str(dest))

            collected_files: list[str] = []
            if resolved_collect_dir is not None and normalized_exts:
                for entry in sorted(tmp_root.iterdir()):
                    if not entry.is_file() or entry.suffix.lower() not in normalized_exts:
                        continue
                    dest_name = f"{uuid.uuid4().hex[:8]}_{entry.name}" if prefix_collected_names else entry.name
                    dest = (resolved_collect_dir / dest_name).resolve()
                    if dest.parent != resolved_collect_dir:
                        continue
                    shutil.copy2(entry, dest)
                    collected_files.append(str(dest))

            return {
                "ok": proc.returncode == 0,
                "blocked": False,
                "runner": runner,
                "returncode": proc.returncode,
                "stdout": (proc.stdout or "").strip(),
                "stderr": (proc.stderr or "").strip(),
                "chart_paths": saved_charts,
                "collected_files": collected_files,
            }
        except subprocess.TimeoutExpired:
            return {
                "ok": False,
                "blocked": False,
                "runner": "timeout",
                "stdout": "",
                "stderr": f"Script exceeded the {effective_timeout:.0f}s sandbox timeout.",
                "chart_paths": [],
                "collected_files": [],
            }
        except Exception as exc:  # noqa: BLE001
            return {
                "ok": False,
                "blocked": False,
                "runner": "error",
                "stdout": "",
                "stderr": str(exc),
                "chart_paths": [],
                "collected_files": [],
            }
        finally:
            shutil.rmtree(tmp_root, ignore_errors=True)

    def run_analysis_script(
        self,
        task_description: str,
        input_filename: str | None = None,
    ) -> dict[str, Any]:
        """Self-healing loop: generate -> execute -> feed traceback back up to 3 attempts."""
        if self._code_generator_fn is None:
            raise RuntimeError("No code generator configured for CodeSandbox.run_analysis_script.")

        last_error: str | None = None
        attempts: list[dict[str, Any]] = []

        for attempt_num in range(1, self.max_retries + 1):
            code = self._code_generator_fn(task_description, input_filename, last_error)
            result = self.execute_script(code, input_filename=input_filename)
            attempts.append(
                {
                    "attempt": attempt_num,
                    "ok": result["ok"],
                    "blocked": result.get("blocked", False),
                    "stderr": result["stderr"],
                }
            )
            if result["ok"]:
                return {
                    **result,
                    "attempts": attempt_num,
                    "attempt_log": attempts,
                }
            if result.get("blocked"):
                # Do not retry policy violations endlessly — report cleanly or let LLM fix safe imports
                last_error = result["stderr"]
            else:
                last_error = result["stderr"] or result["stdout"] or f"Exit code {result.get('returncode')}"

        return {
            "ok": False,
            "blocked": any(a["blocked"] for a in attempts),
            "runner": "self_heal_exhausted",
            "stdout": "",
            "stderr": last_error or "Script failed after maximum retries.",
            "chart_paths": [],
            "attempts": self.max_retries,
            "attempt_log": attempts,
        }
