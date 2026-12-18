"""S00-AC-1: static checks (python-architecture sections 6 and 7) and the whole-tree marker."""

import ast
import re
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
SRC = ROOT / "src" / "relay_sourcing"
FILES = sorted(SRC.rglob("*.py"))


def _rel(path: Path) -> str:
    return path.relative_to(SRC).as_posix()


def _tree(path: Path) -> ast.AST:
    return ast.parse(path.read_text(encoding="utf-8"), str(path))


@pytest.mark.whole_tree
def test_s00_ac1_grep_recipes_clean() -> None:
    problems: list[str] = []
    for path in FILES:
        rel, text = _rel(path), path.read_text(encoding="utf-8")
        tree = _tree(path)
        # ADR-012 / ARCH-08: no model binds tools.
        if re.search(r"bind_tools|tool_choice|tools=", text):
            for number, line in enumerate(text.splitlines(), 1):
                if re.search(
                    r"bind_tools|tool_choice|tools=", line
                ) and not line.lstrip().startswith(("#", '"')):
                    problems.append(f"{rel}:{number}: tools in a model call")
        # Config and clock discipline.
        outside_env = not rel.startswith(("bootstrap/", "mcp_servers/")) and rel != "config.py"
        # The LiteLLM adapter must set its cost-map variable before importing litellm (P3).
        sanctioned = rel == "adapters/litellm_models.py" and not re.search(
            r"getenv|BaseSettings|load_dotenv", text
        )
        if (
            outside_env
            and not sanctioned
            and re.search(r"os\.(environ|getenv)|BaseSettings|load_dotenv", text)
        ):
            problems.append(f"{rel}: environment access outside bootstrap/config/mcp_servers")
        if rel.startswith(("domain/", "graph/", "ml/")) and re.search(
            r"date\.today\(|datetime\.(now|utcnow)\(|time\.time\(", text
        ):
            problems.append(f"{rel}: clock read")
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "hash"
            ):
                problems.append(f"{rel}:{node.lineno}: builtin hash()")
        # Embedding vectors (domain/models.py) are the one sanctioned float use.
        if (
            rel.startswith("domain/")
            and rel != "domain/models.py"
            and re.search(r": float\b|float\(", text)
        ):
            problems.append(f"{rel}: float in domain")
        if rel.startswith("adapters/postgres/"):
            for node in ast.walk(tree):
                if isinstance(node, ast.JoinedStr):
                    head = "".join(
                        v.value
                        for v in node.values
                        if isinstance(v, ast.Constant) and isinstance(v.value, str)
                    )
                    if re.match(
                        r"\s*(SELECT|INSERT|UPDATE|DELETE|CREATE|DROP|ALTER|GRANT)\b", head, re.I
                    ):
                        problems.append(f"{rel}:{node.lineno}: f-string SQL")
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "format"
                    and isinstance(node.func.value, ast.Constant)
                ):
                    problems.append(f"{rel}:{node.lineno}: str.format on a string literal")
    assert problems == []
    # SEC-Q2: OpsClient only in the allowed files.
    allowed = re.compile(
        r"^(ports\.py|graph/deps\.py|graph/nodes/(approval|act)\.py|adapters/(mcp_ops|fakes)\.py|bootstrap/.*)$"
    )
    holders = [_rel(p) for p in FILES if "OpsClient" in p.read_text(encoding="utf-8")]
    assert [h for h in holders if not allowed.match(h)] == []
    # TEST-01: no real clients imported in unit tests.
    pattern = re.compile(r"^\s*(import|from)\s+(litellm|psycopg|slack_bolt)\b", re.MULTILINE)
    offenders = [
        str(p.relative_to(ROOT))
        for p in (ROOT / "tests" / "unit").rglob("*.py")
        if pattern.search(p.read_text())
    ]
    assert offenders == []


@pytest.mark.whole_tree
def test_s00_ac1_third_party_allowlist() -> None:
    std = set(sys.stdlib_module_names) | {"__future__", "relay_sourcing"}
    allow = {
        "domain": {"pydantic"},
        "ports": {"pydantic"},
        "graph": {"langgraph", "pydantic", "typing_extensions"},
    }
    problems: list[str] = []
    for package, allowed in allow.items():
        module = SRC / f"{package}.py"
        files = [module] if module.exists() else sorted((SRC / package).rglob("*.py"))
        for path in files:
            for node in ast.walk(_tree(path)):
                if isinstance(node, ast.Import):
                    tops = {a.name.split(".")[0] for a in node.names}
                elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    tops = {node.module.split(".")[0]}
                else:
                    continue
                for top in sorted(tops - std - allowed):
                    problems.append(f"{_rel(path)}:{node.lineno}: imports {top}")
    assert problems == []


@pytest.mark.whole_tree
def test_s00_ac1_bootstrap_imports_only_build_server() -> None:
    problems: list[str] = []
    for path in sorted((SRC / "bootstrap").glob("*.py")):
        for node in ast.walk(_tree(path)):
            if isinstance(node, ast.ImportFrom) and (node.module or "").startswith(
                "relay_sourcing.mcp_servers."
            ):
                names = {a.name for a in node.names}
                if "main" in names or any(
                    not (n == "build_server" or n.endswith("Deps")) for n in names
                ):
                    problems.append(f"{_rel(path)}:{node.lineno}: imports {sorted(names)}")
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.startswith("relay_sourcing.mcp_servers"):
                        problems.append(f"{_rel(path)}:{node.lineno}: plain import of {alias.name}")
    assert problems == []


def _contracts() -> list[dict[str, object]]:
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    return list(data["tool"]["importlinter"]["contracts"])


@pytest.mark.whole_tree
def test_s00_ac1_lint_imports_passes() -> None:
    executable = Path(sys.executable).parent / "lint-imports"
    result = subprocess.run(
        [str(executable)], cwd=ROOT, capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stdout[-2000:]
    kept = re.search(r"Contracts: (\d+) kept, (\d+) broken", result.stdout)
    assert kept and int(kept.group(2)) == 0 and int(kept.group(1)) == len(_contracts())


def test_s00_ac1_contract_names_cover_rules() -> None:
    names = [str(c["name"]) for c in _contracts()]
    for rule in (
        "ARCH-01",
        "ARCH-02",
        "ARCH-03",
        "ARCH-04",
        "ARCH-05",
        "ARCH-06",
        "ARCH-07",
        "SEC-Q2",
    ):
        assert any(n.startswith(rule) for n in names), rule
    for extra in (
        "ADR-009 litellm only in adapters.litellm_models",
        "SEC-SECRET feeds-mcp holds no DB, keys or ops",
        "ADR-003 valuation-mcp never reaches ops",
        "R1 graph.deps and graph.state are leaves",
    ):
        assert extra in names
    module_names = {
        m
        for c in _contracts()
        for key in ("source_modules", "forbidden_modules")
        for m in c.get(key, [])
    }  # type: ignore[attr-defined]
    for module in module_names:
        if module.startswith("relay_sourcing."):
            dotted = module.removeprefix("relay_sourcing.")
            base = SRC.joinpath(*dotted.split("."))
            assert base.is_dir() or base.with_suffix(".py").exists(), (
                f"contract names missing module {module}"
            )


def test_s00_ac1_httpx2_forbidden_in_inner_layers() -> None:
    inner = {
        c["name"].split()[0]: c
        for c in _contracts()
        if str(c["name"]).startswith(("ARCH-01", "ARCH-02", "ARCH-03", "ARCH-07"))
    }  # type: ignore[union-attr]
    assert set(inner) == {"ARCH-01", "ARCH-02", "ARCH-03", "ARCH-07"}
    for name, contract in inner.items():
        forbidden = set(contract["forbidden_modules"])  # type: ignore[arg-type]
        assert {"httpx", "httpx2", "httpcore2"} <= forbidden, name


def test_s00_ac1_whole_tree_marker_registered() -> None:
    markers = tomllib.loads((ROOT / "pyproject.toml").read_text())["tool"]["pytest"]["ini_options"][
        "markers"
    ]
    assert any(m.startswith("whole_tree:") for m in markers)
    foundation = ROOT / "tests" / "unit" / "foundation"

    def collect(expression: str) -> set[str]:
        result = subprocess.run(
            [sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider",
             "-m", expression, str(foundation)],
            cwd=ROOT, capture_output=True, text=True, check=False,
        )  # fmt: skip
        return {
            line.split("::")[1].split("[")[0] for line in result.stdout.splitlines() if "::" in line
        }

    marked = collect("whole_tree")
    unmarked = collect("not whole_tree and not integration and not live")
    required = {
        "test_s00_ac1_stub_modules_exist", "test_s00_ac1_grep_recipes_clean",
        "test_s00_ac1_third_party_allowlist", "test_s00_ac1_bootstrap_imports_only_build_server",
        "test_s00_ac1_lint_imports_passes", "test_s00_ac15_decision_path_is_ports_alias",
        "test_s00_ac16_no_instantiation_at_import", "test_s00_ac17_build_chat_seam",
        "test_s00_ac17_wire_stubs_read_policy_only",
    }  # fmt: skip
    assert required <= marked
    every = marked | unmarked
    ac2 = {n for n in every if n.startswith("test_s00_ac2_")}
    assert ac2 - marked == {"test_s00_ac2_routers_are_pure"}
    for prefix in ("test_s00_ac3_",):
        assert {n for n in every if n.startswith(prefix)} <= marked
    assert "test_s00_ac9_runtime_loads_child_secrets_per_kind" in marked
    assert "test_s00_ac9_open_runtime_clears_ambient_tracing_env" in marked


def test_s00_ac1_make_targets_exist() -> None:
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    for target in ("check:", "integration:", "e2e:"):
        assert target in makefile
    assert 'pytest -q -m "not integration and not eval and not live"' in makefile
    assert "uv sync --locked" in makefile and "lint-imports" in makefile
