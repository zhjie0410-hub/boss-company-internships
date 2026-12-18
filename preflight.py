"""公开源码包的本地只读检查。用 python -B preflight.py [目录] 运行。

deploy.spec.yaml 使用 JSON 兼容写法。include 逐个列出文件，exclude 优先。
扫描器只报告相对文件名和风险类别，不打印命中的内容。发布前仍需人工复核。
"""

from __future__ import annotations

from fnmatch import fnmatchcase
import json
from pathlib import Path, PureWindowsPath
import re
import stat
import sys

SPEC = "deploy.spec.yaml"
MAX_BYTES = 20 * 1024**2
DIRS = {
    ".git",
    ".venv",
    "venv",
    ".pkgs",
    "__pycache__",
    "node_modules",
    ".next",
    ".cache",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "dist",
    "build",
    ".idea",
    ".vscode",
    "tmp",
    "logs",
    "secrets",
    "browser-profile",
    "profile",
    "profile-remote",
    "user data",
    "data",
    "reports",
    "shots",
    "apply-trace",
    "apply-fail",
}
FILES = """
.env .env.* *.key *.pem *.p12 *.pfx *.jks *.dpapi *.dpapi.tmp pushplus-pending.json
credentials* secrets.* id_rsa* id_ed25519*
config.json config.yaml config.yml *.local.* *state_env*.json *storage_state*.json
*auth_state*.json *login_state*.json *cookie*.json cookies.txt *jobs.json *stats.json
stop.json resume.md* resume.pdf resume.doc* resume.txt *简历*.pdf *简历*.doc*
*.log *.log.* *.db *.db-* *.sqlite *.sqlite-* *.sqlite3 *.sqlite3-* *.csv *.xlsx
*.html *.bak* *.lock *.tmp *.py[cod] *.exe *.dll *.zip *.mp4 .ds_store thumbs.db .coverage
""".split()

# 只报告类别，避免将敏感内容复制到 CI 日志。
SIGNATURES = {
    "疑似 32 位推送密钥": re.compile(r"(?i)(?<![a-f0-9])[a-f0-9]{32}(?![a-f0-9])"),
    "密钥或访问令牌": re.compile(
        r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----|(?:gh[pousr]_|github_pat_)[\w-]{16,}"
        r"|(?:AKIA|ASIA)[A-Z0-9]{16}|\bsk-[\w-]{18,}|xox[baprs]-[\w-]{12,}"
        r"|\beyJ[\w-]{10,}\.[\w-]{8,}\.[\w-]{6,}|https?://[^\s/:@]+:[^\s/@]+@"
        r"|(?i:(?:\bbasic|\bbearer)\s+[\w.~+/-]{12,})"
    ),
    "疑似登录态": re.compile(
        r"(?i)(?:__zp_stoken__|sessionid|zptoken|wt2)\s*=\s*[^;\s]{5,}"
        r'|"cookies"\s*:\s*\[\s*\{|(?:^|\n)\s*(?:set-)?cookie[ \t]*:\s*[\w.-]+='
    ),
    "本机绝对路径": re.compile(
        r"(?i)(?<![\w])(?:[a-z]:[\\/]|/(?:home|Users)/[^/\s]+/|\\\\[^\\\s]+\\(?:Users|[A-Z]\$)\\)"
    ),
    "疑似个人号码": re.compile(r"(?<!\d)(?:1[3-9]\d{9}|\d{6}(?:19|20)\d{9}[\dXx])(?!\d)"),
}
ASSIGNMENT = re.compile(
    r"""(?ix)\b(?:[\w-]{1,48}[_-])?(?:api[_-]?key|token|password|passwd|secret|cookie|authorization|auth_pass)"""
    r"""\b['"]?[ \t]*[:=][ \t]*['"]?([^\s'",;}\]]+)"""
)
PLACEHOLDERS = {"none", "null", "false", "true", "example", "placeholder", "changeme", "..."}


def risks(text: str):
    for label, pattern in SIGNATURES.items():
        if pattern.search(text):
            yield label
    for match in ASSIGNMENT.finditer(text):
        value = match[1].casefold()
        if (
            value in PLACEHOLDERS
            or value.startswith(("<", "$", "os.getenv(", "os.environ", "your_"))
            or re.fullmatch(r"[x*]+", value)
        ):
            continue
        yield "疑似明文凭据"
        break


def safe_name(name: str) -> bool:
    return (
        isinstance(name, str)
        and bool(name)
        and not PureWindowsPath(name).anchor
        and not re.search(r'[\x00-\x1f\\:*?"<>|]', name)
        and all(
            piece and piece == piece.rstrip(" .") and piece.lower() != ".git"
            for piece in name.split("/")
        )
    )


def check_entry(path: Path, *, directory=False):
    info = path.lstat()
    if (
        stat.S_ISLNK(info.st_mode)
        or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise ValueError("符号链接或重解析点")
    if directory:
        if not stat.S_ISDIR(info.st_mode):
            raise ValueError("不是普通目录")
    elif not stat.S_ISREG(info.st_mode):
        raise ValueError("不是普通文件")
    elif info.st_size > MAX_BYTES:
        raise ValueError("超过 20 MiB")


def read_text(path: Path) -> str:
    check_entry(path)
    text = path.read_text(encoding="utf-8-sig")
    if "\x00" in text:
        raise ValueError("二进制文件")
    return text


def manifest(root: Path):
    check_entry(root, directory=True)
    spec = json.loads(read_text(root / SPEC))
    if not isinstance(spec, dict):
        raise ValueError
    included, excluded = spec.get("include"), spec.get("exclude", [])
    if not isinstance(included, list) or not included or not all(map(safe_name, included)):
        raise ValueError
    if len(set(p.casefold() for p in included)) != len(included):
        raise ValueError
    if not isinstance(excluded, list) or not all(
        isinstance(s, str) and s.strip() for s in excluded
    ):
        raise ValueError
    return set(included), [s.replace("\\", "/").strip("/").casefold() for s in excluded]


def main(root: Path) -> int:
    try:
        expected, exclusions = manifest(root)
    except (ValueError, OSError, RecursionError):
        print(f"[拒绝] {SPEC} 或根目录无效。请检查清单格式、相对路径、重复项及链接。")
        return 1
    problems = []
    found = set()

    def scan(folder: Path):
        try:
            entries = sorted(folder.iterdir())
        except OSError:
            problems.append((folder.relative_to(root).as_posix(), "目录不可读"))
            return
        for path in entries:
            rel = path.relative_to(root).as_posix()
            name = path.name.casefold()
            excluded = any(
                fnmatchcase(rel.casefold(), pat) or fnmatchcase(name, pat) for pat in exclusions
            )
            try:
                if stat.S_ISDIR(path.lstat().st_mode):
                    check_entry(path, directory=True)
                    if rel == ".git":
                        continue
                    if excluded or name in DIRS or name.endswith(".egg-info"):
                        problems.append((rel, "禁止上传的目录"))
                    else:
                        scan(path)
                    continue
                found.add(rel)
                check_entry(path)
                if not safe_name(rel):
                    problems.append((rel, "路径不安全"))
                if excluded or (
                    name != ".env.example" and any(fnmatchcase(name, p) for p in FILES)
                ):
                    problems.append((rel, "禁止上传的文件"))
                elif rel not in expected:
                    problems.append((rel, "未列入 include"))
                else:
                    problems.extend((rel, category) for category in risks(read_text(path)))
            except (OSError, UnicodeError):
                problems.append((rel, "文件不可读或不是 UTF-8 文本"))
            except ValueError as error:
                problems.append((rel, str(error)))

    scan(root)
    problems.extend((name, "清单文件缺失或不在可扫描范围") for name in sorted(expected - found))
    if problems:
        for name, reason in problems:
            print(f"[拒绝] {name!r}  {reason}")
        return 1
    print(f"自检通过，共 {len(found)} 个文件，清单一致，未发现已知敏感内容。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).parent))
