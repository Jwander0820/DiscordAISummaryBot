from pathlib import Path
import tempfile
import unittest

from tools.check_documentation import GUIDE, PUBLIC_DOCS, check, link_errors


class DocumentationCheckTests(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name).resolve()
        for path in PUBLIC_DOCS:
            self.write(path, "# 指南\n")
        self.write("discord_bot/cogs/__init__.py", 'EXTENSIONS = ("discord_bot.cogs.demo",)\n')
        self.write("discord_bot/cogs/demo.py", """\
class DemoCog:
    group = app_commands.Group(name="管理")

    @group.command(name="狀態")
    async def status(self):
        pass

    @app_commands.command(name="資訊")
    async def info(self):
        pass
""")
        self.write(".env.example", "SAMPLE_SETTING=0\n")
        self.write("app.py", 'port = os.getenv("SAMPLE_SETTING")\n')
        self.write("discord_bot/db/schema.py", 'CREATE_SQL = "CREATE TABLE IF NOT EXISTS sample_settings (id TEXT)"\n')

    def write(self, path, content):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")

    def test_complete_guide_passes(self):
        self.write(GUIDE, """\
# 指南
| `/管理 狀態` | 查看設定 |
| `/資訊` | 查看資訊 |
| `SAMPLE_SETTING` | 預設停用 |
儲存在 `sample_settings`。
""")
        self.assertEqual(check(self.root), [])

    def test_missing_and_duplicate_documentation_fails(self):
        self.write(GUIDE, "| `/資訊` | 查看資訊 |\n| `/資訊` | 重複資訊 |\n")
        self.assertEqual(check(self.root), [
            "設定指南缺少指令 /管理 狀態",
            "設定指南有多餘或重複的指令 /資訊",
            "設定指南缺少環境變數 SAMPLE_SETTING",
            "設定指南缺少資料表 sample_settings",
        ])

    def test_runtime_environment_variable_missing_from_template_fails(self):
        self.write("app.py", 'port = os.environ["UNLISTED_SETTING"]\n')
        self.assertIn(".env.example 缺少使用中的環境變數 UNLISTED_SETTING", check(self.root))

    def test_public_links_reject_missing_anchor_and_local_only_document(self):
        self.write("docs/maintenance.md", "# 私人維護\n")
        problems = link_errors(self.root, {
            Path("README.md"): "[設定](docs/configuration.md#不存在) [維護](docs/maintenance.md)",
            GUIDE: "# 設定\n",
        })
        self.assertEqual(len(problems), 2)
        self.assertIn("連結找不到章節", problems[0])
        self.assertIn("未列入公開範圍", problems[1])
