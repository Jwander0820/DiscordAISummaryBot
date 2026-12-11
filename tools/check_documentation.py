"""Check the public guides against the repository without importing the Bot."""

from __future__ import annotations

import ast
from collections import Counter
from pathlib import Path
import re
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
GUIDE = Path("docs/configuration.md")
PUBLIC_DOCS = {
    Path("README.md"),
    Path("docs/README.md"),
    GUIDE,
    Path("docs/development.md"),
    Path("docs/social-preview.md"),
    Path("tools/deploy/README.md"),
}


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8-sig")


def registered_commands(root: Path) -> list[str]:
    registry = ast.parse(read(root / "discord_bot/cogs/__init__.py"))
    extensions = next(
        node.value for node in registry.body
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "EXTENSIONS" for target in node.targets)
    )
    commands = []
    for module in ast.literal_eval(extensions):
        cog = ast.parse(read(root / (module.replace(".", "/") + ".py")))
        for cls in (node for node in cog.body if isinstance(node, ast.ClassDef)):
            groups = {
                ast.unparse(node.targets[0]): command_name(node.value)
                for node in cls.body
                if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call)
                and ast.unparse(node.value.func) == "app_commands.Group"
            }
            for method in (node for node in cls.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))):
                for call in method.decorator_list:
                    if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Attribute):
                        continue
                    if call.func.attr != "command":
                        continue
                    parent = ast.unparse(call.func.value)
                    name = command_name(call, method.name)
                    if parent == "app_commands":
                        commands.append("/" + name)
                    elif parent in groups:
                        commands.append(f"/{groups[parent]} {name}")
    return commands


def command_name(call: ast.Call, default: str = "") -> str:
    return next((ast.literal_eval(option.value) for option in call.keywords if option.arg == "name"), default)


def environment_reads(root: Path) -> set[str]:
    keys = set()
    for source in (root / "app.py", *(root / "discord_bot").rglob("*.py")):
        for node in ast.walk(ast.parse(read(source))):
            if isinstance(node, ast.Call) and node.args and ast.unparse(node.func) in {
                "os.getenv", "os.environ.get", "_resolve_int_env",
            }:
                key = node.args[0]
            elif isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Load) and ast.unparse(node.value) == "os.environ":
                key = node.slice
            else:
                continue
            if isinstance(key, ast.Constant) and isinstance(key.value, str):
                keys.add(key.value)
    return keys


def document_body(markdown: str) -> str:
    return re.sub(r"^```[^\n]*\n.*?^```[^\n]*", "", markdown, flags=re.M | re.S)


def heading_anchors(body: str) -> set[str]:
    counts = Counter()
    anchors = set(re.findall(r'<a (?:id|name)="([^"]+)"', body))
    for heading in re.findall(r"^#{1,6}[ \t]+(.+)$", body, flags=re.M):
        slug = re.sub(r"[^\w -]", "", heading.strip().lower()).replace(" ", "-")
        index = counts[slug]
        while (anchor := f"{slug}-{index}" if index else slug) in anchors:
            index += 1
        counts[slug] = index + 1
        anchors.add(anchor)
    return anchors


def link_errors(root: Path, documents: dict[Path, str]) -> list[str]:
    errors = []
    for source, body in documents.items():
        for raw in re.findall(r"\]\(([^\s)]+)\)", body):
            link = urlsplit(raw)
            if link.scheme or link.netloc:
                continue
            label = f"{source.as_posix()}: {raw}"
            target = (root / source.parent / unquote(link.path)).resolve() if link.path else root / source
            if not target.is_relative_to(root):
                errors.append(f"連結超出專案範圍 {label}")
                continue
            relative = target.relative_to(root)
            if target.suffix.lower() == ".md" and relative not in documents:
                errors.append(f"公開文件連到未列入公開範圍的 Markdown {label}")
            elif not target.exists():
                errors.append(f"連結找不到檔案 {label}")
            elif link.fragment and relative in documents:
                if unquote(link.fragment) not in heading_anchors(documents[relative]):
                    errors.append(f"連結找不到章節 {label}")
    return errors


def check(root: Path) -> list[str]:
    root = root.resolve()
    documents = {path: document_body(read(root / path)) for path in sorted(PUBLIC_DOCS)}
    guide = documents[GUIDE]
    documented = Counter(re.findall(r"^\|\s*`(/[^\r\n`]+)`\s*\|", guide, flags=re.M))
    registered = Counter(registered_commands(root))
    errors = [f"設定指南缺少指令 {name}" for name in sorted(registered - documented)]
    errors.extend(f"設定指南有多餘或重複的指令 {name}" for name in sorted(documented - registered))

    sample = read(root / ".env.example")
    keys = set(re.findall(r"^([A-Z][A-Z_0-9]*)=", sample, flags=re.M))
    errors.extend(f".env.example 缺少使用中的環境變數 {key}" for key in sorted(environment_reads(root) - keys))
    tables = set(re.findall(
        r"CREATE TABLE IF NOT EXISTS ([a-z_][a-z_0-9]*)",
        read(root / "discord_bot/db/schema.py"), flags=re.I,
    ))
    variables = set(re.findall(r"^\|\s*([^\|\n]+)\|", guide, flags=re.M))
    present_fields = {name for cell in variables for name in re.findall(r"`([A-Z][A-Z_0-9]*)`", cell)}
    errors.extend(f"設定指南缺少環境變數 {key}" for key in sorted(keys - present_fields))
    errors.extend(f"設定指南缺少資料表 {table}" for table in sorted(tables) if f"`{table}`" not in guide)
    return errors + link_errors(root, documents)


def main() -> int:
    errors = check(ROOT)
    if errors:
        for message in errors:
            print(message)
        return 1
    print("文件一致性檢查通過")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
