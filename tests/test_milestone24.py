"""Milestone 24 tests: isolated Python sandbox, AST import guard, charts copy-out, and 3-retry self-healing."""

from __future__ import annotations

from pathlib import Path

from brain.llm import ALL_VOICE_TOOL_SPECS
from brain.sandbox import CodeSandbox, validate_script_ast
from shared.safety import ToolTier


def test_ast_blocks_forbidden_imports_and_traversal() -> None:
    assert ALL_VOICE_TOOL_SPECS["run_analysis_script"].safety_level == ToolTier.SAFE

    for bad_code in [
        "import os\nprint(os.listdir('.'))",
        "import subprocess\nsubprocess.run(['dir'])",
        "import socket\nsocket.socket()",
        "from shutil import rmtree\nrmtree('.')",
        "import requests\nrequests.get('https://example.com')",
        "open('../../.env').read()",
        "eval('1+1')",
    ]:
        ok, err = validate_script_ast(bad_code)
        assert ok is False, f"Expected block for: {bad_code}"
        assert err

    # Safe data/math/charting imports pass AST validation
    good_code = (
        "import math\nimport statistics\nimport json\nimport csv\nimport datetime\n"
        "import numpy\nimport matplotlib\nprint(math.sqrt(16))\n"
    )
    ok, err = validate_script_ast(good_code)
    assert ok is True and err is None


def test_sandbox_runs_math_csv_and_saves_chart_in_shared_charts_dir(tmp_path: Path) -> None:
    shared_dir = tmp_path / "shared"
    shared_dir.mkdir(parents=True)
    csv_file = shared_dir / "temps.csv"
    csv_file.write_text("reading\n25\n30\n35\n", encoding="utf-8")

    sandbox = CodeSandbox(shared_dir=shared_dir, prefer_docker=False)
    code = (
        "import csv, statistics\n"
        "with open('temps.csv', 'r', encoding='utf-8') as f:\n"
        "    vals = [float(r['reading']) for r in csv.DictReader(f)]\n"
        "print('AVG=' + str(statistics.mean(vals)))\n"
        "with open('temps_chart.png', 'wb') as out:\n"
        "    out.write(b'\\x89PNG\\r\\n\\x1a\\nCHARTDATA')\n"
    )
    res = sandbox.execute_script(code, input_filename="temps.csv", use_docker=False)
    assert res["ok"] is True
    assert "AVG=30.0" in res["stdout"]
    assert len(res["chart_paths"]) == 1
    chart_path = Path(res["chart_paths"][0])
    assert chart_path.parent == shared_dir / "charts"
    assert chart_path.is_file() and chart_path.read_bytes().startswith(b"\x89PNG")


def test_sandbox_self_healing_fixes_error_and_stops_at_3_retries(tmp_path: Path) -> None:
    shared_dir = tmp_path / "shared"

    # Case 1: Try 1 crashes (ZeroDivisionError), Try 2 fixes it and succeeds
    calls_1: list[str | None] = []

    def gen_fix_on_2(_task: str, _inp: str | None, last_err: str | None) -> str:
        calls_1.append(last_err)
        if last_err is None:
            return "print(1 / 0)"
        return "print('FIXED_VALUE=42')"

    sb1 = CodeSandbox(shared_dir=shared_dir, prefer_docker=False, code_generator_fn=gen_fix_on_2)
    r1 = sb1.run_analysis_script("Compute 42")
    assert r1["ok"] is True
    assert r1["attempts"] == 2
    assert "ZeroDivisionError" in (calls_1[1] or "")
    assert "FIXED_VALUE=42" in r1["stdout"]

    # Case 2: Always broken -> stops strictly at 3 retries
    def gen_always_bad(_task: str, _inp: str | None, _last_err: str | None) -> str:
        return "print(unknown_variable_xyz)"

    sb2 = CodeSandbox(shared_dir=shared_dir, prefer_docker=False, code_generator_fn=gen_always_bad)
    r2 = sb2.run_analysis_script("Always fail")
    assert r2["ok"] is False
    assert r2["attempts"] == 3
    assert len(r2["attempt_log"]) == 3
