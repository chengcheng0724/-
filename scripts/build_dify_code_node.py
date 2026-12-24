"""Build a single-file, pure-stdlib Dify Sandbox Code Node from src/policy_calc/."""

from __future__ import annotations

import ast
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SRC_PKG = ROOT / "src" / "policy_calc"
OUT_FILE = ROOT / "deploy" / "dify_nodes" / "policy_calc_dify_node.py"

SOURCE_MODULES = ("config.py", "guardrails.py", "calculator.py")

DIFY_ENTRYPOINT = '''

def main(action: str, payload_json: str = "{}") -> dict:
    """Dify Code Node entrypoint (all outputs are String for universal Dify UI compatibility)."""
    try:
        payload = json.loads(payload_json) if payload_json and payload_json.strip() else {}
        if not isinstance(payload, dict):
            return {
                "ok": "false",
                "summary": "",
                "result_json": "{}",
                "has_guardrail": "false",
                "guardrail_json": "[]",
                "error": "payload_json must decode to a JSON object",
            }
    except Exception as exc:
        return {
            "ok": "false",
            "summary": "",
            "result_json": "{}",
            "has_guardrail": "false",
            "guardrail_json": "[]",
            "error": f"Invalid payload_json: {exc}",
        }

    params = {"action": action, **payload}
    out = dify_main(params)
    if not out.get("ok"):
        return {
            "ok": "false",
            "summary": "",
            "result_json": "{}",
            "has_guardrail": "false",
            "guardrail_json": "[]",
            "error": str(out.get("error", "Unknown error")),
        }
    res = out["result"]
    guardrails = res.get("guardrails", [])
    return {
        "ok": "true",
        "summary": str(res.get("summary", "")),
        "result_json": json.dumps(res, ensure_ascii=False),
        "has_guardrail": "true" if guardrails else "false",
        "guardrail_json": json.dumps(guardrails, ensure_ascii=False),
        "error": "",
    }
'''


def _extract_module_parts(path: Path) -> tuple[list[str], str]:
    """Extract deduplicatable stdlib imports and body source without docstring/relative imports."""
    source = path.read_text(encoding="utf-8")
    lines = source.splitlines()
    tree = ast.parse(source)

    skip_line_ranges: list[tuple[int, int]] = []
    stdlib_imports: list[str] = []

    for idx, node in enumerate(tree.body):
        if (
            idx == 0
            and isinstance(node, ast.Expr)
            and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str)
        ):
            skip_line_ranges.append((node.lineno, node.end_lineno or node.lineno))
            continue

        if isinstance(node, (ast.Import, ast.ImportFrom)):
            start = node.lineno
            end = node.end_lineno or node.lineno
            skip_line_ranges.append((start, end))

            if isinstance(node, ast.ImportFrom):
                if node.module == "__future__" or node.level > 0:
                    continue
            stmt_text = "\n".join(lines[start - 1 : end]).strip()
            if stmt_text:
                stdlib_imports.append(stmt_text)

    skip_lines: set[int] = set()
    for start, end in skip_line_ranges:
        for ln in range(start, end + 1):
            skip_lines.add(ln)

    body_lines = [line for i, line in enumerate(lines, start=1) if i not in skip_lines]
    # Trim leading/trailing blank lines
    while body_lines and not body_lines[0].strip():
        body_lines.pop(0)
    while body_lines and not body_lines[-1].strip():
        body_lines.pop()

    return stdlib_imports, "\n".join(body_lines)


def build_bundle() -> Path:
    """Compile src/policy_calc/*.py into a single Dify Code Node file."""
    collected_imports: list[str] = ["import json"]
    seen_imports: set[str] = {"import json"}
    sections: list[str] = []

    for mod_name in SOURCE_MODULES:
        mod_path = SRC_PKG / mod_name
        imports, body = _extract_module_parts(mod_path)
        for imp in imports:
            if imp not in seen_imports:
                seen_imports.add(imp)
                collected_imports.append(imp)
        sections.append(f"# === Begin {mod_name} ===\n{body}\n# === End {mod_name} ===")

    header = (
        '"""Auto-generated Dify Python Sandbox Code Node for 华兴隆制度核算与合规护栏.\n\n'
        "Source: src/policy_calc/{config.py, guardrails.py, calculator.py}\n"
        "Generator: scripts/build_dify_code_node.py (DO NOT EDIT MANUALLY).\n"
        '"""\n\n'
    )
    import_block = "\n".join(sorted(collected_imports))
    content = header + import_block + "\n\n\n" + "\n\n\n".join(sections) + DIFY_ENTRYPOINT.rstrip() + "\n"

    OUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    OUT_FILE.write_text(content, encoding="utf-8")
    return OUT_FILE


if __name__ == "__main__":
    out_path = build_bundle()
    print(f"Generated Dify Code Node bundle: {out_path}")
