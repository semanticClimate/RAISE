# backend/tests/test_no_hardcoded_models.py
import pathlib
import re

FORBIDDEN_PATTERNS = re.compile(
    r'["\'](gemini-[\w.-]+|gpt-[\w.-]+|BAAI/[\w.-]+|google/embeddinggemma[\w.-]*|urchade/gliner[\w.-]*|jinaai/[\w.-]+|Qwen/[\w.-]+|deepseek-ai/[\w.-]+|casperhansen/[\w.-]+)[\'\"]'
)
FORBIDDEN_UNIVERSITY_PATTERNS = re.compile(
    r'\b(NIPGR|IIT\s+Madras|IITM(?:IC)?|Panjab\s+University|Harvard_University|Dhanbad|IITMRP)\b',
    re.IGNORECASE,
)
FORBIDDEN_INSPIRATION_PATTERNS = re.compile(
    r'\b(harness2|serenityos|serenity|codex|grok-cli|superagent-ai)\b',
    re.IGNORECASE,
)
ALLOWED_FILES = {"config.py", "settings.py"}


def test_no_hardcoded_model_strings():
    src_root = pathlib.Path(__file__).resolve().parent.parent / "src"
    violations = []

    for py_file in src_root.rglob("*.py"):
        if py_file.name in ALLOWED_FILES:
            continue
        for line_no, line in enumerate(py_file.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if not line.strip().startswith("#") and FORBIDDEN_PATTERNS.search(line):
                violations.append(f"{py_file.relative_to(src_root)}:{line_no} -> {line.strip()}")

    assert not violations, "Hardcoded model names found outside config.py:\n" + "\n".join(violations)


def test_no_hardcoded_universities_or_inspiration_names():
    backend_root = pathlib.Path(__file__).resolve().parent.parent
    repo_root = backend_root.parent
    violations = []

    for py_file in (backend_root / "src").rglob("*.py"):
        for line_no, line in enumerate(py_file.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if FORBIDDEN_UNIVERSITY_PATTERNS.search(line):
                violations.append(f"[university] {py_file.relative_to(backend_root)}:{line_no} -> {line.strip()}")
            if FORBIDDEN_INSPIRATION_PATTERNS.search(line):
                violations.append(f"[inspiration] {py_file.relative_to(backend_root)}:{line_no} -> {line.strip()}")

    eval_dir = repo_root / "evaluation"
    if eval_dir.is_dir():
        for py_file in eval_dir.rglob("*.py"):
            for line_no, line in enumerate(py_file.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                if FORBIDDEN_INSPIRATION_PATTERNS.search(line):
                    violations.append(f"[inspiration] {py_file.relative_to(repo_root)}:{line_no} -> {line.strip()}")

    assert not violations, "Hardcoded university or inspiration names found:\n" + "\n".join(violations)
