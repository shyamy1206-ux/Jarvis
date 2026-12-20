"""Milestone 42 tests: Voice-to-CAD Part Fabricator (build123d), sandbox isolation, and 3-attempt self-fix."""

from __future__ import annotations

import importlib.util
import math
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from brain.cad_fabricator import (
    CADFabricator,
    build_cad_wrapper_script,
    extract_named_parameters,
    resolve_cad_part_dir,
    resolve_cad_part_file,
    sanitize_part_name,
    validate_cad_script,
)
from brain.config import Settings
from brain.llm import ALL_VOICE_TOOL_SPECS, VoiceLLMAgent
from brain.sandbox import ALLOWED_IMPORTS, CodeSandbox, validate_script_ast
from brain.server import create_app
from shared.safety import ToolTier

HAS_BUILD123D = importlib.util.find_spec("build123d") is not None

SAMPLE_L_BRACKET_SCRIPT = """from build123d import Box, Cylinder, Align, Pos

# Parametric dimensions (mm)
LENGTH_MM = 60.0
WIDTH_MM = 40.0
HEIGHT_MM = 30.0
THICKNESS_MM = 4.0
HOLE_DIAMETER_MM = 5.0
HOLE_OFFSET_X_MM = 15.0

# Base plate: 60 x 40 x 4 mm
base = Box(LENGTH_MM, WIDTH_MM, THICKNESS_MM, align=(Align.MIN, Align.MIN, Align.MIN))

# Upright flange: 4 x 40 x 30 mm at X = 0
flange = Box(THICKNESS_MM, WIDTH_MM, HEIGHT_MM, align=(Align.MIN, Align.MIN, Align.MIN))

bracket = base + flange

# Two through-holes in the base plate
hole_radius = HOLE_DIAMETER_MM / 2.0
hole1 = Pos(LENGTH_MM - HOLE_OFFSET_X_MM, 12.0, -1.0) * Cylinder(
    hole_radius, THICKNESS_MM + 2.0, align=(Align.CENTER, Align.CENTER, Align.MIN)
)
hole2 = Pos(LENGTH_MM - HOLE_OFFSET_X_MM, WIDTH_MM - 12.0, -1.0) * Cylinder(
    hole_radius, THICKNESS_MM + 2.0, align=(Align.CENTER, Align.CENTER, Align.MIN)
)

result = bracket - hole1 - hole2
"""

EXPECTED_VOLUME_CM3 = (
    (60.0 * 40.0 * 4.0)
    + (4.0 * 40.0 * (30.0 - 4.0))
    - 2.0 * (math.pi * (2.5**2) * 4.0)
) / 1000.0


def test_tool_registered_safe_and_sandbox_allowlist() -> None:
    spec = ALL_VOICE_TOOL_SPECS["design_3d_part"]
    assert spec.safety_level == ToolTier.SAFE
    assert "build123d" in ALLOWED_IMPORTS
    assert "description" in spec.parameters_schema["required"]
    assert "part_name" in spec.parameters_schema["required"]


def test_ast_blocks_forbidden_imports_and_writes_outside_sandbox() -> None:
    bad_scripts = [
        "import os\nprint(os.listdir('.'))",
        "import subprocess\nsubprocess.run(['dir'])",
        "import socket\nsocket.socket()",
        "from shutil import rmtree\nrmtree('.')",
        "import requests\nrequests.get('https://example.com')",
        "import pathlib\npathlib.Path('.').iterdir()",
        "open('../../.env').read()",
        "open('/etc/passwd').read()",
        "from build123d import Box, export_stl\nresult = Box(10, 10, 10)\nexport_stl(result, '../evil.stl')",
        "from build123d import Box, export_step\nresult = Box(10, 10, 10)\nexport_step(result, '/tmp/evil.step')",
        "from build123d import Box, export_gltf\nresult = Box(10, 10, 10)\nexport_gltf(result, 'C:/evil.glb')",
        "eval('1+1')",
    ]
    for bad in bad_scripts:
        ok, err = validate_cad_script(bad)
        assert ok is False, f"Expected AST block for:\n{bad}"
        assert err

    # Safe parametric build123d script and its wrapped export footer pass AST checks.
    ok, err = validate_cad_script(SAMPLE_L_BRACKET_SCRIPT)
    assert ok is True and err is None
    wrapped = build_cad_wrapper_script(SAMPLE_L_BRACKET_SCRIPT, "l_bracket")
    ok_wrap, err_wrap = validate_script_ast(wrapped)
    assert ok_wrap is True and err_wrap is None


def test_part_name_and_path_traversal_guards(tmp_path: Path) -> None:
    assert sanitize_part_name("Sensor Bracket v1") == "sensor_bracket_v1"
    for bad_name in ["", "../escape", "..\\escape", "sub/part", "C:\\evil", "foo%2e%2e%2fbar"]:
        with pytest.raises(ValueError):
            sanitize_part_name(bad_name)

    shared_dir = tmp_path / "shared"
    part_dir = resolve_cad_part_dir(shared_dir, "bracket")
    assert part_dir == (shared_dir / "cad" / "bracket").resolve()
    part_dir.mkdir(parents=True)
    stl_file = part_dir / "bracket.stl"
    stl_file.write_bytes(b"solid test")

    assert resolve_cad_part_file(shared_dir, "bracket", "bracket.stl") == stl_file.resolve()
    for bad_file in ["../secret.txt", "sub/bracket.stl", "bracket.exe", "/etc/passwd"]:
        with pytest.raises(ValueError):
            resolve_cad_part_file(shared_dir, "bracket", bad_file)


def test_extract_named_parameters() -> None:
    params = extract_named_parameters(SAMPLE_L_BRACKET_SCRIPT)
    assert params["LENGTH_MM"] == 60.0
    assert params["WIDTH_MM"] == 40.0
    assert params["HEIGHT_MM"] == 30.0
    assert params["THICKNESS_MM"] == 4.0
    assert params["HOLE_DIAMETER_MM"] == 5.0
    assert params["HOLE_OFFSET_X_MM"] == 15.0


@pytest.mark.skipif(not HAS_BUILD123D, reason="build123d is not installed in this Python environment")
def test_parametric_bracket_exports_stl_step_glb_and_reports_accurate_dimensions(tmp_path: Path) -> None:
    shared_dir = tmp_path / "shared"
    fab = CADFabricator(shared_dir=shared_dir)

    res = fab.run_cad_script(SAMPLE_L_BRACKET_SCRIPT, "l_bracket", description="L-bracket 60x40x30 mm")
    assert res["ok"] is True, res.get("stderr")
    assert res["blocked"] is False
    assert res["part_name"] == "l_bracket"

    expected_dir = (shared_dir / "cad" / "l_bracket").resolve()
    assert Path(res["part_dir"]).resolve() == expected_dir

    stl_path = Path(res["files"]["stl"]).resolve()
    step_path = Path(res["files"]["step"]).resolve()
    glb_path = Path(res["files"]["glb"]).resolve()

    for p in (stl_path, step_path, glb_path):
        assert p.parent == expected_dir
        assert p.is_file()
        assert p.stat().st_size > 0

    assert step_path.read_text(encoding="utf-8", errors="ignore").lstrip().startswith("ISO-10303-21")
    assert glb_path.read_bytes()[:4] == b"glTF"

    dims = res["dimensions_mm"]
    assert dims["length_mm"] == pytest.approx(60.0, abs=0.05)
    assert dims["width_mm"] == pytest.approx(40.0, abs=0.05)
    assert dims["height_mm"] == pytest.approx(30.0, abs=0.05)
    assert res["volume_cm3"] == pytest.approx(EXPECTED_VOLUME_CM3, rel=0.01)

    assert "60.00" in res["spoken_summary"]
    assert "40.00" in res["spoken_summary"]
    assert "30.00" in res["spoken_summary"]
    assert res["parameters"]["HOLE_DIAMETER_MM"] == 5.0


@pytest.mark.skipif(not HAS_BUILD123D, reason="build123d is not installed in this Python environment")
def test_self_fix_loop_recovers_from_geometry_error_and_caps_at_3_attempts(tmp_path: Path) -> None:
    shared_dir = tmp_path / "shared"
    seen_errors: list[str | None] = []

    def gen_fix_on_second(
        _desc: str,
        _name: str,
        _prev_code: str | None,
        last_error: str | None,
    ) -> str:
        seen_errors.append(last_error)
        if last_error is None:
            # Invalid fillet radius larger than box dimensions triggers a real build123d geometry error.
            return (
                "from build123d import Box, fillet\n"
                "LENGTH_MM = 10.0\n"
                "b = Box(LENGTH_MM, 10.0, 10.0)\n"
                "result = fillet(b.edges(), radius=50.0)\n"
            )
        return SAMPLE_L_BRACKET_SCRIPT

    fab_ok = CADFabricator(shared_dir=shared_dir, code_generator_fn=gen_fix_on_second)
    res_ok = fab_ok.design_3d_part("60x40x30 mm L-bracket with two 5 mm holes", "fixed_bracket")
    assert res_ok["ok"] is True, res_ok.get("stderr")
    assert res_ok["attempts"] == 2
    assert seen_errors[0] is None
    assert seen_errors[1]

    # Always-failing generator stops strictly after 3 attempts.
    def gen_always_broken(_desc: str, _name: str, _prev: str | None, _err: str | None) -> str:
        return "from build123d import Box\nresult = Box(0.0, 0.0, 0.0)\n"

    fab_fail = CADFabricator(shared_dir=shared_dir, code_generator_fn=gen_always_broken)
    res_fail = fab_fail.design_3d_part("broken zero-size box", "broken_part")
    assert res_fail["ok"] is False
    assert res_fail["attempts"] == 3
    assert len(res_fail["attempt_log"]) == 3


def test_forbidden_import_blocked_in_run_cad_script(tmp_path: Path) -> None:
    shared_dir = tmp_path / "shared"
    fab = CADFabricator(shared_dir=shared_dir, sandbox=CodeSandbox(shared_dir=shared_dir, prefer_docker=False))
    res = fab.run_cad_script("import os\nprint(os.getcwd())\n", "evil_part")
    assert res["ok"] is False
    assert res["blocked"] is True
    assert res["runner"] == "ast_guard"
    assert "os" in res["stderr"].lower()
    assert not (shared_dir / "cad" / "evil_part" / "evil_part.stl").exists()


def test_api_routes_for_cad_parts(tmp_path: Path) -> None:
    shared_dir = tmp_path / "shared"
    part_dir = shared_dir / "cad" / "mount_plate"
    part_dir.mkdir(parents=True)
    (part_dir / "mount_plate.stl").write_bytes(b"solid mount")
    (part_dir / "mount_plate.step").write_text("ISO-10303-21;\nEND-ISO-10303-21;\n", encoding="utf-8")
    (part_dir / "mount_plate.glb").write_bytes(b"glTF\x02\x00\x00\x00")

    def fake_gen(_desc: str, _name: str, _prev: str | None, _err: str | None) -> str:
        return "import os\nos.system('echo hi')"

    fab = CADFabricator(shared_dir=shared_dir, code_generator_fn=fake_gen)
    cfg = Settings(
        jarvis_shared_dir=str(shared_dir),
        jarvis_db_path=str(tmp_path / "test.db"),
        jarvis_host="test",
    )
    app = create_app(settings=cfg, cad_fabricator=fab)
    with TestClient(app) as client:
        parts_resp = client.get("/api/cad/parts")
        assert parts_resp.status_code == 200
        parts = parts_resp.json()["parts"]
        assert len(parts) == 1
        assert parts[0]["part_name"] == "mount_plate"
        assert set(parts[0]["files"].keys()) == {"stl", "step", "glb"}

        glb_resp = client.get("/api/cad/parts/mount_plate/mount_plate.glb")
        assert glb_resp.status_code == 200
        assert glb_resp.content.startswith(b"glTF")

        traversal_resp = client.get("/api/cad/parts/mount_plate/..%2Fsecret.txt")
        assert traversal_resp.status_code in {400, 404}

        bad_ext_resp = client.get("/api/cad/parts/mount_plate/mount_plate.exe")
        assert bad_ext_resp.status_code == 400


@pytest.mark.asyncio
async def test_voice_agent_dispatches_design_3d_part(tmp_path: Path) -> None:
    shared_dir = tmp_path / "shared"

    def fake_gen(_desc: str, _name: str, _prev: str | None, _err: str | None) -> str:
        return "import os\nos.system('echo hi')"

    fab = CADFabricator(shared_dir=shared_dir, code_generator_fn=fake_gen)
    cfg = Settings(
        jarvis_shared_dir=str(shared_dir),
        jarvis_db_path=str(tmp_path / "test.db"),
        jarvis_host="test",
    )
    agent = VoiceLLMAgent(settings=cfg, cad_fabricator=fab)
    tool_res = await agent.execute_tool(
        "design_3d_part",
        {"description": "evil script test", "part_name": "evil_test"},
    )
    assert tool_res["ok"] is True
    assert tool_res["safety_level"] == ToolTier.SAFE.value
    assert tool_res["output"]["blocked"] is True
    assert tool_res["output"]["attempts"] == 3
