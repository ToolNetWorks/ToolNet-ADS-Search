#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "${ROOT_DIR}"

PYTHON_BIN="python3"
if [[ -x "${ROOT_DIR}/.venv/bin/python" ]]; then
  PYTHON_BIN="${ROOT_DIR}/.venv/bin/python"
fi

BACKEND_ONLY=false
if [[ "${1:-}" == "--backend-only" ]]; then
  BACKEND_ONLY=true
fi

echo "[1/3] Checking offline create_app(), live flags, and static module DAG..."
"${PYTHON_BIN}" - <<'PY'
from __future__ import annotations

import ast
import pathlib
import sys

from backend.app.core.config import Settings
from backend.app.main import create_app

settings = Settings(_env_file=None)
for flag_name in (
    "ads_live_requests_enabled",
    "vision_live_requests_enabled",
    "collector_enabled",
    "collector_live_requests_enabled",
    "video_url_enabled",
    "video_source_live_requests_enabled",
    "ads_sync_enabled",
    "ads_retention_cleanup_enabled",
):
    assert getattr(settings, flag_name) is False, f"{flag_name} must default to False"

app = create_app()
paths = app.openapi().get("paths", {})
print(f"  create_app() OK — OpenAPI paths: {len(paths)}")
assert len(paths) >= 79

# Static AST DAG check (excluding TYPE_CHECKING blocks)
root = pathlib.Path("backend/app")
modules: dict[str, set[str]] = {}
for path in sorted(root.rglob("*.py")):
    rel = path.relative_to(pathlib.Path(".")).with_suffix("")
    mod = ".".join(rel.parts)
    if mod.endswith(".__init__"):
        mod = mod[: -len(".__init__")]
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    deps: set[str] = set()

    def walk_nodes(nodes: list[ast.stmt]) -> None:
        for node in nodes:
            if isinstance(node, ast.If):
                test_src = ast.unparse(node.test)
                if "TYPE_CHECKING" in test_src:
                    continue
                walk_nodes(node.body)
                walk_nodes(node.orelse)
                continue
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.startswith("backend.app"):
                        deps.add(alias.name)
            elif isinstance(node, ast.ImportFrom) and node.module:
                if node.module.startswith("backend.app"):
                    deps.add(node.module)

    walk_nodes(tree.body)
    modules[mod] = deps

# Check architectural boundary: models must not import api/services; repositories must not import api/services
boundary_violations: list[str] = []
for mod, deps in modules.items():
    for dep in deps:
        if mod.startswith("backend.app.models") and (
            dep.startswith("backend.app.api") or dep.startswith("backend.app.services")
        ):
            boundary_violations.append(f"{mod} -> {dep}")
        if mod.startswith("backend.app.repositories") and (
            dep.startswith("backend.app.api") or dep.startswith("backend.app.services")
        ):
            boundary_violations.append(f"{mod} -> {dep}")

assert not boundary_violations, f"Boundary violations: {boundary_violations}"

# Cycle detection via DFS
state: dict[str, int] = {}
cycles: list[list[str]] = []

def dfs(node: str, stack: list[str]) -> None:
    state[node] = 1
    stack.append(node)
    for dep in sorted(modules.get(node, ())):
        if dep not in modules:
            continue
        st = state.get(dep, 0)
        if st == 1:
            idx = stack.index(dep)
            cycles.append(stack[idx:] + [dep])
        elif st == 0:
            dfs(dep, stack)
    stack.pop()
    state[node] = 2

for m in sorted(modules):
    if state.get(m, 0) == 0:
        dfs(m, [])

assert not cycles, f"Static import cycles detected: {cycles}"
print(f"  Static AST DAG OK — {len(modules)} modules, 0 cycles, 0 boundary violations")
PY

echo "[2/3] Scanning tracked repository files for accidental secrets..."
"${PYTHON_BIN}" - <<'PY'
import re
import subprocess
import sys

files = subprocess.check_output(["git", "ls-files"], text=True).splitlines()
patterns = [
    re.compile(r"postgresql(?:\+asyncpg)?://[^/\s{}\"]+?:[^@\s{}\"]+?@(?!127\.0\.0\.1|localhost|example\.|db\.example)"),
    re.compile(r"sk-[A-Za-z0-9]{20,}"),
    re.compile(r"ghp_[A-Za-z0-9]{20,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"ep-(?!example|other)[a-z0-9-]+\.[a-z0-9-]+\.aws\.neon\.tech"),
]
findings: list[tuple[str, str]] = []
for f in files:
    if f.endswith(("package-lock.json", ".png", ".jpg", ".jpeg", ".webp", ".mp4")):
        continue
    try:
        text = open(f, encoding="utf-8", errors="ignore").read()
    except OSError:
        continue
    for pat in patterns:
        if pat.search(text):
            findings.append((f, pat.pattern))

print(f"  Tracked files scanned: {len(files)}, findings: {len(findings)}")
if findings:
    print(findings)
    sys.exit(1)
PY

if [[ "${BACKEND_ONLY}" == "false" ]]; then
  echo "[3/3] Verifying Customer Frontend and Admin Console builds..."
  (cd frontend && npm run typecheck && npm run lint && npm run test && npm run build)
  (cd admin && npm run typecheck && npm run lint && npm run test && npm run build)
else
  echo "[3/3] Skipping Node workspace builds (--backend-only)."
fi

echo "Offline verification completed cleanly."
