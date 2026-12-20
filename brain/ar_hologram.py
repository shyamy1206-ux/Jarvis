"""Milestone 37: Voice-to-AR Hologram generator, strict Three-Live subset validator, and safe GLB loader."""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable
from urllib.parse import quote, unquote

import httpx

from brain.config import Settings

logger = logging.getLogger(__name__)

MAX_SCENE_SCRIPT_CHARS = 16_000
MAX_MODEL_FILE_BYTES = 50 * 1024 * 1024  # 50 MB safety cap

# Strict Three-Live-compatible declarative allowlist.
ALLOWED_THREE_CLASSES: frozenset[str] = frozenset(
    {
        # Geometries
        "BoxGeometry",
        "SphereGeometry",
        "CylinderGeometry",
        "ConeGeometry",
        "TorusGeometry",
        "TorusKnotGeometry",
        "PlaneGeometry",
        "RingGeometry",
        "CircleGeometry",
        "DodecahedronGeometry",
        "OctahedronGeometry",
        "IcosahedronGeometry",
        "TetrahedronGeometry",
        "CapsuleGeometry",
        "EdgesGeometry",
        # Materials
        "MeshStandardMaterial",
        "MeshPhysicalMaterial",
        "MeshPhongMaterial",
        "MeshLambertMaterial",
        "MeshBasicMaterial",
        "LineBasicMaterial",
        "PointsMaterial",
        # Scene graph & helpers
        "Group",
        "Mesh",
        "LineSegments",
        "Points",
        "GridHelper",
        # Lights
        "AmbientLight",
        "DirectionalLight",
        "HemisphereLight",
        "PointLight",
        "SpotLight",
        # Math / utility
        "Color",
        "Vector3",
        "Euler",
    }
)

ALLOWED_THREE_CONSTANTS: frozenset[str] = frozenset(
    {
        "DoubleSide",
        "FrontSide",
        "BackSide",
        "AdditiveBlending",
        "NormalBlending",
    }
)

ALLOWED_MATH_MEMBERS: frozenset[str] = frozenset(
    {
        "PI",
        "E",
        "sin",
        "cos",
        "tan",
        "sqrt",
        "abs",
        "min",
        "max",
        "floor",
        "ceil",
        "round",
        "pow",
    }
)

ALLOWED_PROPERTIES: frozenset[str] = frozenset(
    {
        # Object3D / Mesh / Light transforms & metadata
        "position",
        "rotation",
        "scale",
        "name",
        "userData",
        "layer",
        "label",
        "dimension",
        "sensor",
        "visible",
        "castShadow",
        "receiveShadow",
        "material",
        "geometry",
        "color",
        "emissive",
        "emissiveIntensity",
        "metalness",
        "roughness",
        "opacity",
        "transparent",
        "wireframe",
        "side",
        "blending",
        "intensity",
        "distance",
        "decay",
        "size",
        "x",
        "y",
        "z",
        "text",
        "detail",
        "kind",
        "partName",
        # Allowed methods
        "add",
        "set",
        "setScalar",
        "push",
        "rotateX",
        "rotateY",
        "rotateZ",
        "lookAt",
    }
)

ALLOWED_ROOT_IDENTIFIERS: frozenset[str] = frozenset(
    {
        "THREE",
        "scene",
        "hologram",
        "root",
        "labels",
        "Math",
        "true",
        "false",
        "null",
    }
)

ALLOWED_KEYWORDS: frozenset[str] = frozenset({"const", "let", "new"})

# Explicit denylist checked on raw source (even inside strings/comments) for defense-in-depth.
FORBIDDEN_RAW_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"<\s*/?\s*script\b", "HTML <script> tags are forbidden."),
    (r"<\s*iframe\b", "HTML <iframe> tags are forbidden."),
    (r"<\s*img\b", "HTML <img> tags are forbidden."),
    (r"javascript\s*:", "javascript: URIs are forbidden."),
    (r"data\s*:\s*text/html", "data:text/html URIs are forbidden."),
    (r"https?\s*://", "External URLs are forbidden inside declarative scene scripts."),
    (r"__proto__|prototype|\bconstructor\b", "Prototype/constructor access is forbidden."),
    (r"`", "Template literals are forbidden inside declarative scene scripts."),
    (r"=>", "Arrow functions are forbidden inside declarative scene scripts."),
)

# Forbidden JS keywords checked strictly on code tokens (so harmless label text like "drone with sensor" passes).
FORBIDDEN_CODE_KEYWORDS: frozenset[str] = frozenset(
    {
        "import",
        "export",
        "require",
        "function",
        "class",
        "async",
        "await",
        "while",
        "do",
        "for",
        "try",
        "catch",
        "finally",
        "throw",
        "with",
        "delete",
        "this",
    }
)

FORBIDDEN_IDENTIFIERS: frozenset[str] = frozenset(
    {
        "fetch",
        "XMLHttpRequest",
        "WebSocket",
        "EventSource",
        "window",
        "document",
        "cookie",
        "globalThis",
        "global",
        "self",
        "top",
        "parent",
        "frames",
        "navigator",
        "location",
        "history",
        "localStorage",
        "sessionStorage",
        "indexedDB",
        "caches",
        "eval",
        "Function",
        "AsyncFunction",
        "GeneratorFunction",
        "setTimeout",
        "setInterval",
        "setImmediate",
        "requestAnimationFrame",
        "postMessage",
        "BroadcastChannel",
        "Worker",
        "SharedWorker",
        "ServiceWorker",
        "alert",
        "confirm",
        "prompt",
        "open",
        "close",
        "process",
        "Reflect",
        "Proxy",
        "Object",
        "Array",
        "String",
        "Number",
        "Boolean",
        "RegExp",
        "Date",
        "Error",
        "Promise",
        "Symbol",
        "BigInt",
        "JSON",
        "innerHTML",
        "outerHTML",
        "insertAdjacentHTML",
        "createElement",
        "appendChild",
        "write",
        "writeln",
        "src",
        "href",
        "atob",
        "btoa",
        "TextDecoder",
        "TextEncoder",
        "URL",
        "Blob",
        "FormData",
        "AbortController",
        "Headers",
        "Request",
        "Response",
    }
)

_TOKEN_RE = re.compile(
    r"""
    (?P<COMMENT>//[^\n]*|/\*[\s\S]*?\*/)
    | (?P<STRING>'(?:\\.|[^'\\])*'|"(?:\\.|[^"\\])*")
    | (?P<HEX>0[xX][0-9a-fA-F]+)
    | (?P<NUMBER>\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)
    | (?P<IDENT>[A-Za-z_$][A-Za-z0-9_$]*)
    | (?P<OP>[=+\-*/.,:;(){}\[\]])
    | (?P<WS>\s+)
    | (?P<BAD>.)
    """,
    re.VERBOSE,
)

HOLOGRAM_SYSTEM_PROMPT = """You are JARVIS generating a tiny, safe, declarative Three.js scene script compatible with the Three-Live subset.

Strict rules:
1. Output ONLY plain JavaScript statements (no markdown fences, no explanations, no HTML).
2. Use ONLY these globals: `THREE`, `root` (a THREE.Group already placed on the user's desk), `labels` (an array for floating callouts), and `Math`.
3. Use ONLY clean blue-and-white hologram materials (hex colors like 0x2563eb, 0x3b82f6, 0x93c5fd, 0xe0f2fe, 0xffffff).
4. Use real-world desk scale in meters (total width roughly 0.25 to 0.45 m, height 0.15 to 0.35 m, resting cleanly at y >= 0).
5. Allowed constructors: THREE.BoxGeometry, SphereGeometry, CylinderGeometry, ConeGeometry, TorusGeometry, TorusKnotGeometry, PlaneGeometry, RingGeometry, CircleGeometry, DodecahedronGeometry, OctahedronGeometry, IcosahedronGeometry, CapsuleGeometry, EdgesGeometry, MeshStandardMaterial, MeshPhysicalMaterial, MeshPhongMaterial, MeshLambertMaterial, MeshBasicMaterial, LineBasicMaterial, PointsMaterial, Group, Mesh, LineSegments, GridHelper, AmbientLight, DirectionalLight, HemisphereLight, PointLight, Color, Vector3, Euler.
6. Tag key meshes with `.name` (e.g. `base_layer`, `core_layer`, `top_layer`) so voice commands like "highlight the top layer" work.
7. Push up to 4 concise floating labels using:
   `labels.push({ text: "Top Layer", detail: "24 cm x 16 cm", position: [0, 0.26, 0], partName: "top_layer" });`
8. NEVER use fetch, eval, window, document, DOM APIs, URLs, imports, loops, functions, template literals, or bracket indexing except numeric literal arrays like `[0, 0.1, 0]`.
"""


def resolve_glb_model_path(shared_dir: str | Path, model_filename: str) -> Path:
    """Strictly resolve a .glb file inside JARVIS_SHARED_DIR/models/, blocking all traversal."""
    raw = str(model_filename or "")
    if not raw.strip():
        raise ValueError("model_filename must not be empty.")
    if "\x00" in raw:
        raise ValueError("Null byte in model_filename is forbidden.")

    # Reject URL-encoded traversal attempts as well as literal separators.
    decoded = unquote(raw)
    for candidate_str in (raw, decoded):
        if ".." in candidate_str:
            raise ValueError(f"Path traversal blocked in model_filename: '{model_filename}'.")
        if candidate_str.startswith(("/", "\\")):
            raise ValueError(f"Absolute path blocked in model_filename: '{model_filename}'.")
        if re.match(r"^[A-Za-z]:", candidate_str):
            raise ValueError(f"Drive-letter path blocked in model_filename: '{model_filename}'.")
        if "/" in candidate_str or "\\" in candidate_str:
            raise ValueError(
                f"Subdirectory traversal blocked: '{model_filename}' must be a direct filename inside models/."
            )

    if Path(raw).suffix.lower() != ".glb":
        raise ValueError(f"Only .glb files are supported for AR holograms, got '{raw}'.")

    models_dir = (Path(shared_dir) / "models").resolve()
    candidate = (models_dir / raw).resolve()

    if candidate == models_dir or candidate.parent != models_dir or models_dir not in candidate.parents:
        raise ValueError(f"Model path escapes JARVIS_SHARED_DIR/models/: '{model_filename}'.")

    if not candidate.exists():
        raise FileNotFoundError(f"GLB model '{raw}' not found in JARVIS_SHARED_DIR/models/.")
    if not candidate.is_file():
        raise ValueError(f"GLB model path '{raw}' is not a regular file.")

    size = candidate.stat().st_size
    if size > MAX_MODEL_FILE_BYTES:
        raise ValueError(f"GLB model '{raw}' exceeds maximum size ({MAX_MODEL_FILE_BYTES} bytes).")

    return candidate


def list_glb_models(shared_dir: str | Path) -> list[dict[str, Any]]:
    """List valid .glb files directly inside JARVIS_SHARED_DIR/models/."""
    models_dir = (Path(shared_dir) / "models").resolve()
    if not models_dir.is_dir():
        return []
    items: list[dict[str, Any]] = []
    for path in sorted(models_dir.iterdir()):
        try:
            resolved = path.resolve()
            if resolved.parent != models_dir or not resolved.is_file() or resolved.suffix.lower() != ".glb":
                continue
            stat = resolved.stat()
            items.append(
                {
                    "filename": resolved.name,
                    "size_bytes": stat.st_size,
                    "url": f"/api/ar/models/{quote(resolved.name)}",
                }
            )
        except OSError:
            continue
    return items


def strip_markdown_fences(raw_text: str) -> str:
    """Strip optional ```js / ```javascript fences around LLM-generated scene scripts."""
    text = (raw_text or "").strip()
    fence_match = re.match(r"^```(?:javascript|js)?\s*\n([\s\S]*?)\n```$", text, re.IGNORECASE)
    if fence_match:
        return fence_match.group(1).strip()
    return text


def validate_threejs_scene_script(code: str) -> tuple[bool, str | None]:
    """Strictly validate a declarative Three.js (Three-Live subset) script via allowlist.

    Returns ``(True, None)`` when safe, or ``(False, reason)`` on any violation.
    """
    if not isinstance(code, str) or not code.strip():
        return False, "Scene script is empty."
    if len(code) > MAX_SCENE_SCRIPT_CHARS:
        return False, f"Scene script exceeds maximum length of {MAX_SCENE_SCRIPT_CHARS} characters."

    for pattern, reason in FORBIDDEN_RAW_PATTERNS:
        if re.search(pattern, code, re.IGNORECASE):
            return False, reason

    tokens: list[tuple[str, str]] = []
    for match in _TOKEN_RE.finditer(code):
        kind = match.lastgroup or ""
        val = match.group(0)
        if kind in {"WS", "COMMENT"}:
            continue
        if kind == "BAD":
            return False, f"Disallowed character '{val}' in scene script."
        if kind == "STRING":
            lowered = val.lower()
            if "<script" in lowered or "javascript:" in lowered or "http://" in lowered or "https://" in lowered:
                return False, "Unsafe content inside string literal."
            if "__proto__" in lowered or "constructor" in lowered or "eval(" in lowered:
                return False, "Unsafe code pattern inside string literal."
        tokens.append((kind, val))

    if not tokens:
        return False, "Scene script contains no executable statements."

    declared_vars: set[str] = set()
    bracket_depth = 0
    brace_depth = 0
    paren_depth = 0

    for i, (kind, val) in enumerate(tokens):
        prev_kind, prev_val = tokens[i - 1] if i > 0 else ("", "")
        next_kind, next_val = tokens[i + 1] if i + 1 < len(tokens) else ("", "")

        if kind == "OP":
            if val == "[":
                # Allow array literals only in expression positions, never computed member access `obj[expr]`.
                if prev_kind in {"IDENT", "NUMBER"} or prev_val in {")", "]"}:
                    return False, "Computed bracket property access (obj[key]) is forbidden."
                bracket_depth += 1
            elif val == "]":
                bracket_depth -= 1
                if bracket_depth < 0:
                    return False, "Unbalanced closing bracket ']'."
            elif val == "{":
                brace_depth += 1
            elif val == "}":
                brace_depth -= 1
                if brace_depth < 0:
                    return False, "Unbalanced closing brace '}'."
            elif val == "(":
                paren_depth += 1
            elif val == ")":
                paren_depth -= 1
                if paren_depth < 0:
                    return False, "Unbalanced closing parenthesis ')'."
            continue

        if kind != "IDENT":
            continue

        if val in FORBIDDEN_CODE_KEYWORDS:
            return False, f"Unsafe JS keyword blocked: '{val}'."

        if val in FORBIDDEN_IDENTIFIERS:
            return False, f"Forbidden identifier blocked: '{val}'."

        if val in ALLOWED_KEYWORDS:
            if val == "new":
                # Must strictly be `new THREE.<AllowedClass>(...)`
                if (
                    i + 3 >= len(tokens)
                    or tokens[i + 1] != ("IDENT", "THREE")
                    or tokens[i + 2] != ("OP", ".")
                    or tokens[i + 3][0] != "IDENT"
                ):
                    return False, "Only 'new THREE.<AllowedClass>(...)' constructors are permitted."
                cls_name = tokens[i + 3][1]
                if cls_name not in ALLOWED_THREE_CLASSES:
                    return False, f"THREE.{cls_name} is not in the declarative allowlist."
            continue

        # Member access right after `.`
        if prev_kind == "OP" and prev_val == ".":
            prev2 = tokens[i - 2] if i >= 2 else ("", "")
            if prev2 == ("IDENT", "THREE"):
                if val not in ALLOWED_THREE_CLASSES and val not in ALLOWED_THREE_CONSTANTS:
                    return False, f"THREE.{val} is not in the declarative allowlist."
            elif prev2 == ("IDENT", "Math"):
                if val not in ALLOWED_MATH_MEMBERS:
                    return False, f"Math.{val} is not in the declarative allowlist."
            else:
                if val not in ALLOWED_PROPERTIES:
                    return False, f"Property or method '.{val}' is not in the declarative allowlist."
            continue

        # Object literal key (`{ color: 0x2563eb }`)
        if brace_depth > 0 and next_kind == "OP" and next_val == ":" and prev_val in {"{", ","}:
            if val not in ALLOWED_PROPERTIES:
                return False, f"Object literal key '{val}' is not in the declarative allowlist."
            continue

        # Variable declaration (`const foo = ...` / `let bar = ...`)
        if prev_kind == "IDENT" and prev_val in {"const", "let"}:
            if val in ALLOWED_ROOT_IDENTIFIERS or val in ALLOWED_KEYWORDS:
                return False, f"Cannot shadow reserved identifier '{val}'."
            if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", val):
                return False, f"Invalid variable name '{val}'."
            declared_vars.add(val)
            continue

        # Free identifier check
        if val in ALLOWED_ROOT_IDENTIFIERS or val in declared_vars:
            continue

        return False, f"Disallowed identifier '{val}' (not declared or not in allowlist)."

    if bracket_depth != 0 or brace_depth != 0 or paren_depth != 0:
        return False, "Unbalanced brackets, braces, or parentheses in scene script."

    return True, None


def build_fallback_scene_script(
    description: str,
    *,
    sensor_labels: list[dict[str, Any]] | None = None,
) -> str:
    """Build a clean blue-and-white multi-layer declarative Three.js hologram script."""
    clean_desc = re.sub(r"['\"\\\r\n]", " ", (description or "Jarvis Hologram").strip())[:48]
    lowered = clean_desc.lower()

    is_circular = any(k in lowered for k in ("motor", "turbine", "orb", "sphere", "radar", "drone", "ring", "atom"))

    lines = [
        "// JARVIS declarative Three-Live hologram",
        "const baseMat = new THREE.MeshStandardMaterial({ color: 0x1d4ed8, metalness: 0.35, roughness: 0.3, transparent: true, opacity: 0.85 });",
        "const coreMat = new THREE.MeshStandardMaterial({ color: 0x3b82f6, metalness: 0.25, roughness: 0.25, emissive: 0x1d4ed8, emissiveIntensity: 0.35, transparent: true, opacity: 0.88 });",
        "const topMat = new THREE.MeshStandardMaterial({ color: 0xe0f2fe, metalness: 0.2, roughness: 0.2, emissive: 0x3b82f6, emissiveIntensity: 0.25, transparent: true, opacity: 0.92 });",
        "const edgeMat = new THREE.LineBasicMaterial({ color: 0x93c5fd, transparent: true, opacity: 0.9 });",
    ]

    if is_circular:
        lines.extend(
            [
                "const baseGeo = new THREE.CylinderGeometry(0.15, 0.17, 0.035, 32);",
                "const baseMesh = new THREE.Mesh(baseGeo, baseMat);",
                "baseMesh.name = 'base_layer';",
                "baseMesh.position.set(0, 0.018, 0);",
                "root.add(baseMesh);",
                "const coreGeo = new THREE.SphereGeometry(0.085, 28, 20);",
                "const coreMesh = new THREE.Mesh(coreGeo, coreMat);",
                "coreMesh.name = 'core_layer';",
                "coreMesh.position.set(0, 0.145, 0);",
                "root.add(coreMesh);",
                "const topGeo = new THREE.TorusGeometry(0.125, 0.014, 16, 48);",
                "const topMesh = new THREE.Mesh(topGeo, topMat);",
                "topMesh.name = 'top_layer';",
                "topMesh.position.set(0, 0.145, 0);",
                "topMesh.rotation.set(Math.PI / 2, 0, 0);",
                "root.add(topMesh);",
                "const outerRing = new THREE.Mesh(new THREE.TorusGeometry(0.155, 0.006, 12, 48), topMat);",
                "outerRing.name = 'outer_ring';",
                "outerRing.position.set(0, 0.145, 0);",
                "outerRing.rotation.set(Math.PI / 3, 0, 0.4);",
                "root.add(outerRing);",
            ]
        )
    else:
        lines.extend(
            [
                "const baseGeo = new THREE.BoxGeometry(0.30, 0.035, 0.22);",
                "const baseMesh = new THREE.Mesh(baseGeo, baseMat);",
                "baseMesh.name = 'base_layer';",
                "baseMesh.position.set(0, 0.018, 0);",
                "root.add(baseMesh);",
                "const baseEdges = new THREE.LineSegments(new THREE.EdgesGeometry(baseGeo), edgeMat);",
                "baseEdges.position.set(0, 0.018, 0);",
                "root.add(baseEdges);",
                "const coreGeo = new THREE.BoxGeometry(0.24, 0.05, 0.17);",
                "const coreMesh = new THREE.Mesh(coreGeo, coreMat);",
                "coreMesh.name = 'core_layer';",
                "coreMesh.position.set(0, 0.085, 0);",
                "root.add(coreMesh);",
                "const topGeo = new THREE.BoxGeometry(0.18, 0.04, 0.12);",
                "const topMesh = new THREE.Mesh(topGeo, topMat);",
                "topMesh.name = 'top_layer';",
                "topMesh.position.set(0, 0.155, 0);",
                "root.add(topMesh);",
                "const topEdges = new THREE.LineSegments(new THREE.EdgesGeometry(topGeo), edgeMat);",
                "topEdges.position.set(0, 0.155, 0);",
                "root.add(topEdges);",
                "const node = new THREE.Mesh(new THREE.OctahedronGeometry(0.025, 0), topMat);",
                "node.name = 'beacon_node';",
                "node.position.set(0, 0.215, 0);",
                "root.add(node);",
            ]
        )

    # Floating labels (dimensions + optional live sensor names)
    label_specs = list(sensor_labels or [])[:2]
    if label_specs:
        for idx, item in enumerate(label_specs):
            safe_txt = re.sub(r"['\"\\\r\n]", " ", str(item.get("text", "Sensor")))[:28]
            safe_det = re.sub(r"['\"\\\r\n]", " ", str(item.get("detail", "")))[:28]
            x_off = -0.13 if idx == 0 else 0.13
            lines.append(
                f"labels.push({{ text: '{safe_txt}', detail: '{safe_det}', position: [{x_off}, 0.22, 0.08], partName: 'core_layer' }});"
            )

    lines.extend(
        [
            f"labels.push({{ text: '{clean_desc}', detail: '30 x 22 x 22 cm', position: [0, 0.265, 0], partName: 'top_layer' }});",
            "labels.push({ text: 'Base Layer', detail: '30 x 22 cm', position: [-0.17, 0.03, 0.11], partName: 'base_layer' });",
            "labels.push({ text: 'Top Layer', detail: '18 x 12 cm', position: [0.14, 0.165, 0.06], partName: 'top_layer' });",
        ]
    )
    return "\n".join(lines)


def parse_hologram_voice_command(text: str) -> dict[str, Any]:
    """Parse a natural voice command into an AR viewer manipulation event."""
    cleaned = (text or "").strip()
    lowered = cleaned.lower()

    if not lowered:
        return {"action": "noop", "raw_text": cleaned, "spoken_reply": "No AR command heard."}

    if any(p in lowered for p in ("zoom in", "scale up", "make it bigger", "enlarge", "closer")):
        return {"action": "zoom_in", "factor": 1.25, "raw_text": cleaned, "spoken_reply": "Zooming in."}
    if any(p in lowered for p in ("zoom out", "scale down", "make it smaller", "shrink", "further")):
        return {"action": "zoom_out", "factor": 0.8, "raw_text": cleaned, "spoken_reply": "Zooming out."}
    if "solid" in lowered or "unwire" in lowered or "wireframe off" in lowered:
        return {"action": "wireframe_off", "raw_text": cleaned, "spoken_reply": "Switching to solid view."}
    if "wireframe" in lowered or "wire frame" in lowered or "x-ray" in lowered or "xray" in lowered:
        return {"action": "wireframe_on", "raw_text": cleaned, "spoken_reply": "Wireframe mode enabled."}
    if "clear highlight" in lowered or "unhighlight" in lowered or "reset color" in lowered:
        return {"action": "clear_highlight", "raw_text": cleaned, "spoken_reply": "Clearing highlight."}
    if "highlight" in lowered:
        if "top" in lowered:
            target = "top_layer"
        elif "base" in lowered or "bottom" in lowered:
            target = "base_layer"
        elif "core" in lowered or "middle" in lowered or "center" in lowered:
            target = "core_layer"
        else:
            m = re.search(r"highlight\s+(?:the\s+)?([a-z0-9_ -]+)", lowered)
            target = (m.group(1).strip().replace(" ", "_") if m else "top_layer")[:40]
        return {
            "action": "highlight_layer",
            "target": target,
            "raw_text": cleaned,
            "spoken_reply": f"Highlighting {target.replace('_', ' ')}.",
        }
    if "stop rotat" in lowered or "pause rotat" in lowered or "freeze" in lowered:
        return {"action": "set_rotate", "enabled": False, "raw_text": cleaned, "spoken_reply": "Rotation paused."}
    if "start rotat" in lowered or "resume rotat" in lowered or "spin" in lowered:
        return {"action": "set_rotate", "enabled": True, "raw_text": cleaned, "spoken_reply": "Rotation resumed."}
    if "rotate left" in lowered or "turn left" in lowered:
        return {"action": "rotate_step", "delta_rad": -0.5236, "raw_text": cleaned, "spoken_reply": "Rotating left."}
    if "rotate right" in lowered or "turn right" in lowered:
        return {"action": "rotate_step", "delta_rad": 0.5236, "raw_text": cleaned, "spoken_reply": "Rotating right."}
    if "hide label" in lowered or "labels off" in lowered:
        return {"action": "set_labels", "visible": False, "raw_text": cleaned, "spoken_reply": "Labels hidden."}
    if "show label" in lowered or "labels on" in lowered:
        return {"action": "set_labels", "visible": True, "raw_text": cleaned, "spoken_reply": "Labels shown."}
    if "reset" in lowered:
        return {"action": "reset", "raw_text": cleaned, "spoken_reply": "Resetting hologram view."}

    return {"action": "unknown", "raw_text": cleaned, "spoken_reply": f"AR command not recognized: {cleaned}"}


@dataclass
class ARHologramManager:
    """Generates, validates, tracks, and broadcasts AR holograms to Android Chrome WebXR clients."""

    settings: Settings
    genai_client: Any | None = None
    http_client: httpx.AsyncClient | None = None
    broadcast_fn: Callable[[str, dict[str, Any]], Awaitable[None]] | None = None
    sensor_reader_fn: Callable[[], dict[str, Any]] | None = None
    active_hologram: dict[str, Any] | None = field(default=None)

    def _collect_sensor_labels(self) -> list[dict[str, Any]]:
        if self.sensor_reader_fn is None:
            return []
        try:
            snap = self.sensor_reader_fn()
            readings = snap.get("readings") if isinstance(snap, dict) else []
            labels: list[dict[str, Any]] = []
            for item in (readings or [])[:3]:
                if isinstance(item, dict):
                    topic = str(item.get("topic") or "sensor").split("/")[-1]
                    value = item.get("value")
                    unit = str(item.get("unit") or "")
                    labels.append(
                        {
                            "text": topic.replace("_", " ").title(),
                            "detail": f"{value}{(' ' + unit) if unit else ''}".strip(),
                        }
                    )
            return labels
        except Exception as exc:  # noqa: BLE001
            logger.debug("Skipping sensor labels for hologram: %s", exc)
            return []

    def _generate_via_gemini(self, prompt: str) -> str:
        client = self.genai_client
        if client is None:
            if not self.settings.gemini_api_key:
                raise RuntimeError("GEMINI_API_KEY not configured.")
            from google import genai

            client = genai.Client(api_key=self.settings.gemini_api_key)
        resp = client.models.generate_content(
            model=self.settings.gemini_model,
            contents=[{"role": "user", "parts": [{"text": prompt}]}],
            config={
                "system_instruction": HOLOGRAM_SYSTEM_PROMPT,
            },
        )
        return strip_markdown_fences(str(getattr(resp, "text", None) or ""))

    async def _generate_via_ollama(self, prompt: str) -> str:
        url = f"{self.settings.ollama_base_url.rstrip('/')}/api/chat"
        payload = {
            "model": self.settings.ollama_model,
            "stream": False,
            "messages": [
                {"role": "system", "content": HOLOGRAM_SYSTEM_PROMPT},
                {"role": "user", "content": prompt},
            ],
        }
        owns_client = self.http_client is None
        client = self.http_client or httpx.AsyncClient(timeout=15.0)
        try:
            resp = await client.post(url, json=payload)
            resp.raise_for_status()
            data = resp.json()
        finally:
            if owns_client:
                await client.aclose()
        content = str((data.get("message") or {}).get("content") or "")
        return strip_markdown_fences(content)

    async def generate_scene_script(
        self,
        description: str,
        *,
        sensor_labels: list[dict[str, Any]] | None = None,
    ) -> tuple[str, str]:
        """Generate and strictly validate a declarative Three.js scene script.

        Returns ``(script_code, source)`` where source is ``"gemini"``, ``"ollama"``, or ``"fallback"``.
        """
        prompt = f"Create a clean blue-and-white 3D hologram of: {description.strip()}"
        if sensor_labels:
            prompt += f"\nOptional live sensor labels to attach: {json.dumps(sensor_labels)}"

        # 1. Try Gemini if configured or injected
        if self.genai_client is not None or self.settings.gemini_api_key:
            try:
                candidate = self._generate_via_gemini(prompt)
                ok, reason = validate_threejs_scene_script(candidate)
                if ok:
                    return candidate, "gemini"
                logger.warning("Gemini hologram script rejected by validator: %s", reason)
            except Exception as exc:  # noqa: BLE001
                logger.info("Gemini hologram generation unavailable: %s", exc)

        # 2. Try local Ollama
        try:
            candidate = await self._generate_via_ollama(prompt)
            ok, reason = validate_threejs_scene_script(candidate)
            if ok:
                return candidate, "ollama"
            logger.warning("Ollama hologram script rejected by validator: %s", reason)
        except Exception as exc:  # noqa: BLE001
            logger.info("Ollama hologram generation unavailable: %s", exc)

        # 3. Safe built-in declarative blueprint
        fallback = build_fallback_scene_script(description, sensor_labels=sensor_labels)
        ok, reason = validate_threejs_scene_script(fallback)
        if not ok:
            raise RuntimeError(f"Fallback hologram failed validation: {reason}")
        return fallback, "fallback"

    async def project_hologram(
        self,
        description: str,
        model_filename: str | None = None,
    ) -> dict[str, Any]:
        """SAFE tool handler: project either a validated local .glb or a validated Three-Live scene."""
        desc = (description or "").strip() or "JARVIS Hologram"
        sensor_labels = self._collect_sensor_labels()

        if model_filename:
            resolved = resolve_glb_model_path(self.settings.jarvis_shared_dir, model_filename)
            payload: dict[str, Any] = {
                "mode": "glb",
                "description": desc,
                "model_filename": resolved.name,
                "model_url": f"/api/ar/models/{quote(resolved.name)}",
                "size_bytes": resolved.stat().st_size,
                "labels": [
                    {
                        "text": desc[:32],
                        "detail": resolved.name,
                        "position": [0, 0.28, 0],
                        "partName": "model_root",
                    },
                    *[
                        {
                            "text": lbl["text"],
                            "detail": lbl["detail"],
                            "position": [-0.14 if i == 0 else 0.14, 0.22, 0.08],
                            "partName": "model_root",
                        }
                        for i, lbl in enumerate(sensor_labels[:2])
                    ],
                ],
                "viewer_url": "/dashboard/ar",
                "validated": True,
                "source": "local_glb",
            }
        else:
            script, source = await self.generate_scene_script(desc, sensor_labels=sensor_labels)
            payload = {
                "mode": "scene_script",
                "description": desc,
                "scene_script": script,
                "labels": sensor_labels,
                "viewer_url": "/dashboard/ar",
                "validated": True,
                "source": source,
            }

        self.active_hologram = payload
        if self.broadcast_fn is not None:
            await self.broadcast_fn("ar_hologram", payload)
        return payload

    async def dispatch_voice_command(self, text: str) -> dict[str, Any]:
        """Parse and broadcast a live AR voice command over the existing dashboard WebSocket."""
        cmd = parse_hologram_voice_command(text)
        if self.broadcast_fn is not None and cmd["action"] not in {"noop", "unknown"}:
            await self.broadcast_fn("ar_command", cmd)
        return cmd
