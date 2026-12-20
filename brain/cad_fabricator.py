"""Milestone 42: Voice-to-CAD Part Fabricator using isolated Python build123d sandbox."""

from __future__ import annotations

import ast
import json
import logging
import re
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote, unquote

import httpx

from brain.config import Settings, get_settings
from brain.sandbox import CodeSandbox, validate_script_ast

logger = logging.getLogger(__name__)

CAD_MAX_RETRIES = 3
DEFAULT_CAD_TIMEOUT_S = 60.0
PART_NAME_MAX_LEN = 64
ALLOWED_CAD_EXPORT_EXTENSIONS: tuple[str, ...] = (".stl", ".step", ".glb")
ALLOWED_CAD_SERVE_EXTENSIONS: frozenset[str] = frozenset({".stl", ".step", ".glb", ".py"})
METRICS_MARKER = "__JARVIS_CAD_METRICS__:"

CAD_SYSTEM_PROMPT = """You are a senior mechanical CAD engineer writing parametric Python scripts using `build123d`.

Rules (STRICT):
1. Return ONLY raw Python code (no markdown fences, no commentary).
2. All dimensions MUST be in millimeters (mm).
3. Define ALL key dimensions as clear, UPPER_SNAKE_CASE named numeric variables at the very top of the script
   (e.g. `LENGTH_MM = 60.0`, `WIDTH_MM = 40.0`, `HEIGHT_MM = 25.0`, `WALL_THICKNESS_MM = 4.0`, `HOLE_DIAMETER_MM = 5.0`)
   so follow-up voice edits like "make the holes 1 mm wider" only need to update those variables.
4. Import ONLY from `build123d` (and optionally `math`). NEVER import `os`, `sys`, `subprocess`, `socket`, `shutil`, `pathlib`, `requests`, or any other module.
5. Do NOT read or write files directly and do NOT use absolute paths or `..`.
6. Assign the final solid/compound shape to a top-level variable named `result` (or `part`).
7. Keep geometry watertight, manifold, and 3D-printable (positive wall thickness, valid fillet radii smaller than adjacent edges).
"""

CodeGeneratorFn = Callable[[str, str, str | None, str | None], str]


def sanitize_part_name(raw_name: str) -> str:
    """Validate and slugify a CAD part name strictly preventing path traversal."""
    raw = str(raw_name or "").strip()
    if not raw:
        raise ValueError("part_name must not be empty.")
    if "\x00" in raw:
        raise ValueError("Null byte in part_name is forbidden.")

    decoded = unquote(raw)
    for candidate in (raw, decoded):
        if ".." in candidate:
            raise ValueError(f"Path traversal blocked in part_name: '{raw_name}'.")
        if "/" in candidate or "\\" in candidate:
            raise ValueError(f"Path separator blocked in part_name: '{raw_name}'.")
        if re.match(r"^[A-Za-z]:", candidate):
            raise ValueError(f"Drive-letter path blocked in part_name: '{raw_name}'.")

    slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", raw.lower()).strip("_-")
    if not slug:
        raise ValueError(f"Invalid part_name: '{raw_name}'.")
    return slug[:PART_NAME_MAX_LEN]


def resolve_cad_root(shared_dir: str | Path) -> Path:
    """Return resolved JARVIS_SHARED_DIR/cad/ directory path."""
    return (Path(shared_dir) / "cad").resolve()


def resolve_cad_part_dir(shared_dir: str | Path, part_name: str) -> Path:
    """Strictly resolve JARVIS_SHARED_DIR/cad/<safe_part_name>/."""
    safe_name = sanitize_part_name(part_name)
    cad_root = resolve_cad_root(shared_dir)
    part_dir = (cad_root / safe_name).resolve()
    if part_dir == cad_root or part_dir.parent != cad_root or cad_root not in part_dir.parents:
        raise ValueError(f"Part directory escapes JARVIS_SHARED_DIR/cad/: '{part_name}'.")
    return part_dir


def resolve_cad_part_file(shared_dir: str | Path, part_name: str, filename: str) -> Path:
    """Strictly resolve an exported CAD file inside JARVIS_SHARED_DIR/cad/<part_name>/."""
    part_dir = resolve_cad_part_dir(shared_dir, part_name)
    raw = str(filename or "").strip()
    if not raw or "\x00" in raw:
        raise ValueError("Invalid filename.")
    decoded = unquote(raw)
    for candidate in (raw, decoded):
        if ".." in candidate or "/" in candidate or "\\" in candidate or Path(candidate).is_absolute():
            raise ValueError(f"Path traversal blocked in filename: '{filename}'.")
        if re.match(r"^[A-Za-z]:", candidate):
            raise ValueError(f"Drive-letter path blocked in filename: '{filename}'.")

    resolved = (part_dir / raw).resolve()
    if resolved.parent != part_dir or not resolved.is_relative_to(part_dir):
        raise ValueError(f"File path escapes part directory: '{filename}'.")
    if resolved.suffix.lower() not in ALLOWED_CAD_SERVE_EXTENSIONS:
        raise ValueError(f"Unsupported CAD file extension: '{resolved.suffix}'.")
    if not resolved.is_file():
        raise FileNotFoundError(f"CAD file '{raw}' not found for part '{part_name}'.")
    return resolved


def list_cad_parts(shared_dir: str | Path) -> list[dict[str, Any]]:
    """List exported CAD parts inside JARVIS_SHARED_DIR/cad/."""
    cad_root = resolve_cad_root(shared_dir)
    if not cad_root.is_dir():
        return []
    parts: list[dict[str, Any]] = []
    for entry in sorted(cad_root.iterdir(), key=lambda p: p.name.lower()):
        try:
            resolved_dir = entry.resolve()
            if resolved_dir.parent != cad_root or not resolved_dir.is_dir():
                continue
            part_name = sanitize_part_name(resolved_dir.name)
            files: dict[str, dict[str, Any]] = {}
            for ext in ALLOWED_CAD_EXPORT_EXTENSIONS:
                f = resolved_dir / f"{part_name}{ext}"
                if f.is_file():
                    key = ext.lstrip(".")
                    files[key] = {
                        "filename": f.name,
                        "size_bytes": f.stat().st_size,
                        "url": f"/api/cad/parts/{quote(part_name)}/{quote(f.name)}",
                    }
            if not files:
                continue
            meta_path = resolved_dir / "metadata.json"
            meta: dict[str, Any] = {}
            if meta_path.is_file():
                try:
                    loaded = json.loads(meta_path.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict):
                        meta = loaded
                except Exception:  # noqa: BLE001
                    meta = {}
            parts.append(
                {
                    "part_name": part_name,
                    "files": files,
                    "dimensions_mm": meta.get("dimensions_mm"),
                    "volume_cm3": meta.get("volume_cm3"),
                    "parameters": meta.get("parameters", {}),
                    "description": meta.get("description", ""),
                }
            )
        except Exception:  # noqa: BLE001
            continue
    return parts


def strip_markdown_fences(raw_text: str) -> str:
    """Strip optional ```python ... ``` fences around LLM-generated CAD code."""
    text = (raw_text or "").strip()
    fence = re.match(r"^```(?:python|py)?\s*\n([\s\S]*?)\n```$", text, re.IGNORECASE)
    if fence:
        return fence.group(1).strip()
    return text


def extract_named_parameters(code: str) -> dict[str, float | int]:
    """Extract top-level named numeric variables (e.g. LENGTH_MM = 60.0) from a CAD script."""
    params: dict[str, float | int] = {}
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return params

    def _eval_num(node: ast.expr) -> float | int | None:
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            return node.value
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            inner = _eval_num(node.operand)
            if inner is None:
                return None
            return inner if isinstance(node.op, ast.UAdd) else -inner
        return None

    for stmt in tree.body:
        if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
            val = _eval_num(stmt.value)
            if val is not None:
                params[stmt.targets[0].id] = val
        elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) and stmt.value is not None:
            val = _eval_num(stmt.value)
            if val is not None:
                params[stmt.target.id] = val
    return params


def validate_cad_script(code: str) -> tuple[bool, str | None]:
    """Validate generated build123d script against Milestone 24's AST allowlist policy."""
    if not isinstance(code, str) or not code.strip():
        return False, "CAD script is empty."
    return validate_script_ast(code)


def build_cad_wrapper_script(user_code: str, part_name: str) -> str:
    """Append an AST-safe export & metrics block exporting STL, STEP, and GLB inside temp dir."""
    safe_name = sanitize_part_name(part_name)
    stl_name = f"{safe_name}.stl"
    step_name = f"{safe_name}.step"
    glb_name = f"{safe_name}.glb"

    footer = f"""

# --- JARVIS Milestone 42 Auto-Export & Measurement Footer ---
import json as _jarvis_json
from build123d import export_gltf as _jarvis_export_gltf
from build123d import export_step as _jarvis_export_step
from build123d import export_stl as _jarvis_export_stl

_jarvis_candidate = None
for _jarvis_key in ("result", "part", "model", "shape"):
    if _jarvis_key in dir() and _jarvis_key in locals():
        _jarvis_val = locals()[_jarvis_key]
        if _jarvis_val is not None:
            _jarvis_candidate = _jarvis_val
            break

if _jarvis_candidate is None:
    raise ValueError("CAD script must assign the final geometry to 'result' or 'part'.")

if hasattr(_jarvis_candidate, "part") and not callable(getattr(_jarvis_candidate, "bounding_box", None)):
    _jarvis_candidate = _jarvis_candidate.part

_jarvis_bbox = _jarvis_candidate.bounding_box()
_jarvis_size = _jarvis_bbox.size
_jarvis_min = _jarvis_bbox.min
_jarvis_max = _jarvis_bbox.max
_jarvis_length_mm = round(float(_jarvis_size.X), 3)
_jarvis_width_mm = round(float(_jarvis_size.Y), 3)
_jarvis_height_mm = round(float(_jarvis_size.Z), 3)
_jarvis_volume_mm3 = abs(float(_jarvis_candidate.volume))
_jarvis_volume_cm3 = round(_jarvis_volume_mm3 / 1000.0, 4)

_jarvis_export_stl(_jarvis_candidate, "{stl_name}")
_jarvis_export_step(_jarvis_candidate, "{step_name}")
try:
    _jarvis_export_gltf(_jarvis_candidate, "{glb_name}", binary=True)
except TypeError:
    _jarvis_export_gltf(_jarvis_candidate, "{glb_name}")

_jarvis_metrics = {{
    "part_name": "{safe_name}",
    "dimensions_mm": {{
        "length_mm": _jarvis_length_mm,
        "width_mm": _jarvis_width_mm,
        "height_mm": _jarvis_height_mm,
    }},
    "bbox_min_mm": [round(float(_jarvis_min.X), 3), round(float(_jarvis_min.Y), 3), round(float(_jarvis_min.Z), 3)],
    "bbox_max_mm": [round(float(_jarvis_max.X), 3), round(float(_jarvis_max.Y), 3), round(float(_jarvis_max.Z), 3)],
    "volume_mm3": round(_jarvis_volume_mm3, 3),
    "volume_cm3": _jarvis_volume_cm3,
}}
print("{METRICS_MARKER}" + _jarvis_json.dumps(_jarvis_metrics))
"""
    return f"{user_code.rstrip()}\n{footer}"


def _parse_metrics_from_stdout(stdout: str) -> dict[str, Any] | None:
    """Extract JSON metrics line printed by the CAD wrapper footer."""
    for line in reversed((stdout or "").splitlines()):
        stripped = line.strip()
        if stripped.startswith(METRICS_MARKER):
            raw_json = stripped[len(METRICS_MARKER) :].strip()
            data = json.loads(raw_json)
            if isinstance(data, dict):
                return data
    return None


def _format_spoken_summary(part_name: str, dimensions_mm: dict[str, float], volume_cm3: float) -> str:
    """Return a crisp voice-friendly confirmation string with exact mm and cm³ values."""
    length = dimensions_mm["length_mm"]
    width = dimensions_mm["width_mm"]
    height = dimensions_mm["height_mm"]
    return (
        f"Created {part_name}. "
        f"Dimensions are {length:.2f} by {width:.2f} by {height:.2f} millimeters, "
        f"with a volume of {volume_cm3:.2f} cubic centimeters. "
        f"Exported STL, STEP, and GLB files."
    )


class CADFabricator:
    """Generates, validates, sandboxes, and exports parametric build123d parts."""

    def __init__(
        self,
        *,
        shared_dir: str | Path = "data/shared",
        settings: Settings | None = None,
        genai_client: Any | None = None,
        sandbox: CodeSandbox | None = None,
        code_generator_fn: CodeGeneratorFn | None = None,
        max_retries: int = CAD_MAX_RETRIES,
        timeout_seconds: float = DEFAULT_CAD_TIMEOUT_S,
    ) -> None:
        self.settings = settings or get_settings()
        self.shared_dir = Path(shared_dir)
        self.cad_root = resolve_cad_root(self.shared_dir)
        self.genai_client = genai_client
        self.max_retries = max(1, min(int(max_retries), CAD_MAX_RETRIES))
        self.timeout_seconds = max(1.0, min(float(timeout_seconds), 90.0))
        self.sandbox = sandbox or CodeSandbox(
            shared_dir=self.shared_dir,
            timeout_seconds=self.timeout_seconds,
            prefer_docker=False,
        )
        self._code_generator_fn = code_generator_fn

    def _build_user_prompt(
        self,
        description: str,
        part_name: str,
        previous_code: str | None,
        last_error: str | None,
    ) -> str:
        parts = [
            f"Design a parametric 3D-printable part named '{part_name}'.",
            f"Specification: {description.strip()}",
            "Use millimeter dimensions and clear named variables at the top of the file.",
            "Assign the final geometry to `result`.",
        ]
        if previous_code:
            parts.append(f"\nPrevious script:\n{previous_code.strip()}")
        if last_error:
            parts.append(
                f"\nThe previous attempt failed with this error:\n{last_error.strip()}\n"
                "Fix the error cleanly and return the complete updated Python script only."
            )
        return "\n".join(parts)

    def _generate_via_gemini(self, prompt: str) -> str:
        client = self.genai_client
        if client is None:
            if not self.settings.gemini_api_key:
                raise RuntimeError("GEMINI_API_KEY is not configured.")
            from google import genai

            client = genai.Client(api_key=self.settings.gemini_api_key)
        response = client.models.generate_content(
            model=self.settings.gemini_model,
            contents=f"{CAD_SYSTEM_PROMPT}\n\n{prompt}",
        )
        text = getattr(response, "text", "") or ""
        if not text.strip():
            raise RuntimeError("Gemini returned an empty CAD script.")
        return text

    def _generate_via_ollama(self, prompt: str) -> str:
        base_url = (self.settings.ollama_base_url or "http://localhost:11434").rstrip("/")
        model = self.settings.ollama_model or "qwen2.5:7b"
        with httpx.Client(timeout=45.0) as client:
            resp = client.post(
                f"{base_url}/api/generate",
                json={
                    "model": model,
                    "prompt": f"{CAD_SYSTEM_PROMPT}\n\n{prompt}",
                    "stream": False,
                },
            )
            resp.raise_for_status()
            data = resp.json()
        text = str(data.get("response", "")).strip()
        if not text:
            raise RuntimeError("Ollama returned an empty CAD script.")
        return text

    def _generate_cad_code(
        self,
        description: str,
        part_name: str,
        previous_code: str | None,
        last_error: str | None,
    ) -> str:
        if self._code_generator_fn is not None:
            return strip_markdown_fences(
                self._code_generator_fn(description, part_name, previous_code, last_error)
            )

        prompt = self._build_user_prompt(description, part_name, previous_code, last_error)
        errors: list[str] = []

        if self.genai_client is not None or self.settings.gemini_api_key:
            try:
                return strip_markdown_fences(self._generate_via_gemini(prompt))
            except Exception as exc:  # noqa: BLE001
                logger.info("Gemini CAD generation unavailable: %s", exc)
                errors.append(f"Gemini: {exc}")

        try:
            return strip_markdown_fences(self._generate_via_ollama(prompt))
        except Exception as exc:  # noqa: BLE001
            logger.info("Ollama CAD generation unavailable: %s", exc)
            errors.append(f"Ollama: {exc}")

        detail = "; ".join(errors) if errors else "No LLM backend configured."
        raise RuntimeError(f"Could not generate build123d script ({detail})")

    def run_cad_script(
        self,
        code: str,
        part_name: str,
        *,
        description: str = "",
        use_docker: bool = False,
    ) -> dict[str, Any]:
        """Validate AST, execute a build123d script in Milestone 24's sandbox, and export STL/STEP/GLB."""
        safe_name = sanitize_part_name(part_name)
        part_dir = resolve_cad_part_dir(self.shared_dir, safe_name)

        ok, err = validate_cad_script(code)
        if not ok:
            return {
                "ok": False,
                "blocked": True,
                "runner": "ast_guard",
                "part_name": safe_name,
                "stdout": "",
                "stderr": err or "Blocked by sandbox AST policy.",
                "files": {},
                "dimensions_mm": None,
                "volume_cm3": None,
                "parameters": extract_named_parameters(code),
            }

        wrapped_code = build_cad_wrapper_script(code, safe_name)
        wrapped_ok, wrapped_err = validate_script_ast(wrapped_code)
        if not wrapped_ok:
            return {
                "ok": False,
                "blocked": True,
                "runner": "ast_guard",
                "part_name": safe_name,
                "stdout": "",
                "stderr": wrapped_err or "Wrapped CAD script blocked by AST policy.",
                "files": {},
                "dimensions_mm": None,
                "volume_cm3": None,
                "parameters": extract_named_parameters(code),
            }

        sandbox_result = self.sandbox.execute_script(
            wrapped_code,
            use_docker=use_docker,
            collect_dir=part_dir,
            collect_extensions=ALLOWED_CAD_EXPORT_EXTENSIONS,
            prefix_collected_names=False,
            timeout_seconds=self.timeout_seconds,
        )

        if not sandbox_result.get("ok"):
            stderr = sandbox_result.get("stderr") or sandbox_result.get("stdout") or "CAD script execution failed."
            if "No module named 'build123d'" in stderr:
                stderr = (
                    "build123d is not installed in this Python environment. "
                    "Install it with: pip install build123d"
                )
            return {
                "ok": False,
                "blocked": bool(sandbox_result.get("blocked", False)),
                "runner": sandbox_result.get("runner", "subprocess_isolated"),
                "part_name": safe_name,
                "stdout": sandbox_result.get("stdout", ""),
                "stderr": stderr,
                "files": {},
                "dimensions_mm": None,
                "volume_cm3": None,
                "parameters": extract_named_parameters(code),
            }

        metrics = _parse_metrics_from_stdout(sandbox_result.get("stdout", ""))
        if not metrics or "dimensions_mm" not in metrics or "volume_cm3" not in metrics:
            return {
                "ok": False,
                "blocked": False,
                "runner": sandbox_result.get("runner", "subprocess_isolated"),
                "part_name": safe_name,
                "stdout": sandbox_result.get("stdout", ""),
                "stderr": "CAD script completed without emitting bounding box and volume metrics.",
                "files": {},
                "dimensions_mm": None,
                "volume_cm3": None,
                "parameters": extract_named_parameters(code),
            }

        expected_files: dict[str, str] = {}
        missing: list[str] = []
        for ext in ALLOWED_CAD_EXPORT_EXTENSIONS:
            out_path = (part_dir / f"{safe_name}{ext}").resolve()
            if out_path.parent != part_dir or not out_path.is_file() or out_path.stat().st_size == 0:
                missing.append(f"{safe_name}{ext}")
            else:
                expected_files[ext.lstrip(".")] = str(out_path)

        if missing:
            return {
                "ok": False,
                "blocked": False,
                "runner": sandbox_result.get("runner", "subprocess_isolated"),
                "part_name": safe_name,
                "stdout": sandbox_result.get("stdout", ""),
                "stderr": f"Missing or empty exported CAD files: {', '.join(missing)}",
                "files": expected_files,
                "dimensions_mm": metrics["dimensions_mm"],
                "volume_cm3": metrics["volume_cm3"],
                "parameters": extract_named_parameters(code),
            }

        parameters = extract_named_parameters(code)
        dimensions_mm = {
            "length_mm": float(metrics["dimensions_mm"]["length_mm"]),
            "width_mm": float(metrics["dimensions_mm"]["width_mm"]),
            "height_mm": float(metrics["dimensions_mm"]["height_mm"]),
        }
        volume_cm3 = float(metrics["volume_cm3"])

        # Persist clean parametric script + metrics strictly inside cad/<part_name>/ for follow-up voice edits.
        script_out = (part_dir / f"{safe_name}.py").resolve()
        if script_out.parent == part_dir:
            script_out.write_text(code.rstrip() + "\n", encoding="utf-8")

        preview_urls = {
            "stl_url": f"/api/cad/parts/{quote(safe_name)}/{quote(f'{safe_name}.stl')}",
            "step_url": f"/api/cad/parts/{quote(safe_name)}/{quote(f'{safe_name}.step')}",
            "glb_url": f"/api/cad/parts/{quote(safe_name)}/{quote(f'{safe_name}.glb')}",
            "hud3d_url": f"/dashboard/hud3d?cad_part={quote(safe_name)}",
            "ar_url": f"/dashboard/ar?cad_part={quote(safe_name)}",
        }
        spoken_summary = _format_spoken_summary(safe_name, dimensions_mm, volume_cm3)

        metadata = {
            "part_name": safe_name,
            "description": description.strip(),
            "dimensions_mm": dimensions_mm,
            "bbox_min_mm": metrics.get("bbox_min_mm"),
            "bbox_max_mm": metrics.get("bbox_max_mm"),
            "volume_mm3": metrics.get("volume_mm3"),
            "volume_cm3": volume_cm3,
            "parameters": parameters,
            "files": expected_files,
            "preview_urls": preview_urls,
        }
        meta_out = (part_dir / "metadata.json").resolve()
        if meta_out.parent == part_dir:
            meta_out.write_text(json.dumps(metadata, indent=2), encoding="utf-8")

        return {
            "ok": True,
            "blocked": False,
            "runner": sandbox_result.get("runner", "subprocess_isolated"),
            "part_name": safe_name,
            "part_dir": str(part_dir),
            "files": expected_files,
            "script_path": str(script_out),
            "dimensions_mm": dimensions_mm,
            "bbox_min_mm": metrics.get("bbox_min_mm"),
            "bbox_max_mm": metrics.get("bbox_max_mm"),
            "volume_mm3": metrics.get("volume_mm3"),
            "volume_cm3": volume_cm3,
            "parameters": parameters,
            "preview_urls": preview_urls,
            "spoken_summary": spoken_summary,
            "stdout": sandbox_result.get("stdout", ""),
            "stderr": sandbox_result.get("stderr", ""),
        }

    def design_3d_part(self, description: str, part_name: str) -> dict[str, Any]:
        """SAFE tool: generate variable-driven build123d code, run sandboxed, self-fix up to 3 attempts."""
        safe_name = sanitize_part_name(part_name)
        desc = (description or "").strip()
        if not desc:
            raise ValueError("description must not be empty.")

        # Reuse prior parametric script if revising an existing part (e.g. "make the holes 1 mm wider").
        part_dir = resolve_cad_part_dir(self.shared_dir, safe_name)
        existing_script = part_dir / f"{safe_name}.py"
        previous_code: str | None = (
            existing_script.read_text(encoding="utf-8") if existing_script.is_file() else None
        )
        last_error: str | None = None
        attempt_log: list[dict[str, Any]] = []

        for attempt_num in range(1, self.max_retries + 1):
            code = self._generate_cad_code(desc, safe_name, previous_code, last_error)
            result = self.run_cad_script(code, safe_name, description=desc)
            attempt_log.append(
                {
                    "attempt": attempt_num,
                    "ok": result["ok"],
                    "blocked": result.get("blocked", False),
                    "stderr": result.get("stderr", ""),
                }
            )
            if result["ok"]:
                return {
                    **result,
                    "attempts": attempt_num,
                    "attempt_log": attempt_log,
                }
            previous_code = code
            last_error = result.get("stderr") or "Unknown CAD generation error."

        return {
            "ok": False,
            "blocked": any(a["blocked"] for a in attempt_log),
            "runner": "self_fix_exhausted",
            "part_name": safe_name,
            "files": {},
            "dimensions_mm": None,
            "volume_cm3": None,
            "parameters": {},
            "attempts": self.max_retries,
            "attempt_log": attempt_log,
            "stderr": last_error or "CAD generation failed after maximum retries.",
            "spoken_summary": (
                f"I could not build {safe_name} after {self.max_retries} attempts. "
                f"Last error: {last_error or 'geometry generation failed'}."
            ),
        }
