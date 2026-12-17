# 环境配置与工作区说明

源码本身不包含虚拟环境、密钥、浏览器、模型权重或教材数据。新工作区需按以下清单准备。

## 1. 依赖清单

| 组件 | 准备方式 | 常用覆盖环境变量 |
|---|---|---|
| **Python 3.12** | 建 `.venv-linux`，装 `requirements-python.txt` 和 `pip install --no-build-isolation -e .` | `AIFORSTUDY_PYTHON` |
| **大模型凭据** | 默认读 `.secrets/deepseek.env`（`DEEPSEEK_API_KEY`），详见 [模型配置](account-runtime.md) | `DEEPSEEK_API_KEY`、`AIFORSTUDY_MODEL_BASE_URL` |
| **MinerU（解析新 PDF）** | 放 `.secrets/mineru.env`（`MINERU_API_TOKEN`） | `MINERU_API_TOKEN` / `MINERU_API_KEY` / `MINERU_TOKEN` |
| **Manim 动画渲染** | 运行 `bash tools/manim_worker/install_manim_env.sh` 建独立 `.venv-manim-linux`；需系统有 `ffmpeg`、`latex`、`dvisvgm` 和中文字体 | `AIFORSTUDY_MANIM_PYTHON` |
| **浏览器与 Node 验收** | 项目根运行 `npm ci`（装 `playwright`、`jsdom`）；Chromium 默认查 `.devtools/chrome/chrome-linux64/chrome`，否则查 `PATH` | `AIFS_BROWSER_NODE`、`AIFS_BROWSER_EXECUTABLE`、`AIFS_PLAYWRIGHT_MODULE` |
| **配音（可选）** | 默认在 `config/narration.json` 中已关闭；需要时见 [配音配置](narration-providers.md) | `AIFORSTUDY_TTS_*`、`AIFORSTUDY_TTS_LOCK_FILE` |
| **视频解析（可选）** | 参考 `config/video-analysis.example.json` | `AIFORSTUDY_VIDEO_ASR_PYTHON`、`AIFORSTUDY_VIDEO_ASR_MODEL`、`AIFORSTUDY_VIDEO_OCR_PYTHON`、`AIFORSTUDY_VIDEO_SAMPLE` |

运行 `./aifs capabilities --json` 检查依赖。其中 `sandbox:chromium` 会用当前工作区选定的 Playwright 实际启动并关闭 Chromium。需要媒体取证或浏览器验收的 `release` 运行要求该项为 `available: true`。

**Ubuntu 下出现 `No usable sandbox` 时**，先用 `journalctl -k` 查看是否有 AppArmor 拒绝创建用户命名空间的记录。Ubuntu 23.10 引入了这项限制，24.04 默认启用。若日志确认拒绝，可将 `AIFS_BROWSER_EXECUTABLE` 指向已有适用 AppArmor 配置的系统浏览器。对于自定义安装，请管理员在 `/etc/apparmor.d/` 为其管理的 Chromium 可执行文件按确切路径授予 `userns,` 权限并加载配置。用运行 AIStudy 的同一用户重跑探针确认结果。[Ubuntu 官方配置示例](https://documentation.ubuntu.com/release-notes/24.04/#unprivileged-user-namespace-restrictions)

## 2. 入口与路径规则

- **`./aifs`（源码入口）**：默认使用当前源码目录和 `.venv-linux/bin/python`，会自动屏蔽外部残留的 `PYTHONPATH` / `AIFORSTUDY_WORKSPACE`，避免串环境；传 `--workspace <路径>` 可操作其他工作区。
- **安装的 `aifs` / `python -m aiforstudy`**：按 `--workspace` > `AIFORSTUDY_WORKSPACE` > 当前目录向上查找 `config/books.json` 的顺序确定工作区。
- **相对路径**：配置文件里的相对路径一律相对于当前选定的工作区根目录解析。

## 3. 工作区数据放哪里

| 内容 | 默认路径 |
|---|---|
| 导入的原始 PDF 与记录 | `data/raw/`、`data/_migration/imports.json` |
| 书架登记与解析结果 | `config/books.json`、`data/parse/<book_id>/` |
| 运行过程产物、日志与状态 | `data/books/<book_id>/runs/<run_id>/` |
| 教材准备复用指针 | `data/books/<book_id>/prepared/current.json` |

## 4. 首次制作一本教材

1. 跑 `./aifs books --json` 确认环境正常。
2. 跑 `./aifs ui --port 8765 --open` 打开工作台，选择 PDF 并点击“导入并登记”。
3. 新书尚无目录时，先选“全本 / 仅准备教材”完成解析，再按章节或单元跑 `plan` / `run`。

## 5. 注意事项

- 不同工作区的数据、缓存和凭据完全隔离，不要直接把别的目录的 `runs/` 拷过来混跑。
- 源码打包或提交 Git 时，确保排除 `.secrets/`、`.venv*/`、`.devtools/`、`node_modules/`、`data/`、`outputs/` 和 `.cache/`（已在 `.gitignore` 中配置）。
- `tests/integration/test_animation_browser.py` 需要自备测试视频夹具（`AIFORSTUDY_ANIMATION_TEST_MEDIA`，默认 `tests/fixtures/animation-t07`），缺失时会跳过或报错。
