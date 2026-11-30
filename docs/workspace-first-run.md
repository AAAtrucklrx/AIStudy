# 干净工作区首次运行

源码包包含源码、必要资源、配置、测试和依赖声明，不附虚拟环境、权重、浏览器、已鉴权账号、教材或运行记录。验收报告与修复记录放在源码目录外；列书或启动 UI 不代表制作能力已就绪。

## 入口与配置优先级

| 入口或配置 | 选择顺序与约束 |
|---|---|
| 源码 `./aifs` | `AIFORSTUDY_PYTHON` > 源码根 `.venv-linux/bin/python`；相对解释器路径按源码根解析。显式 `--workspace` > 自身工作区。清除继承的 `AIFORSTUDY_WORKSPACE`/`PYTHONHOME`，将 `PYTHONPATH` 固定到本源码 `src` 与根目录，使用 `-P` 排除调用者 cwd |
| 安装的 `aifs` / `python -m aiforstudy` | 显式 `--workspace` > `AIFORSTUDY_WORKSPACE` > cwd 祖先的 `config/books.json`；找不到即失败。使用调用者选择的解释器/安装包 |
| UI | 构造时固定绝对工作区，后台复用；不切换 cwd 或全局工作区变量 |
| 模型角色 | `roles.<角色>` > `models.json` 顶层 |
| HTTP 凭据 | 对应非空 `env:NAME` > `secrets_file`；未选文件时仅标准 `DEEPSEEK_API_KEY` 回退工作区 `.secrets/deepseek.env` |
| HTTP URL | deepseek 的 `AIFORSTUDY_MODEL_BASE_URL` > 角色 > 顶层；account/local-compatible 不用此覆盖 |
| Manim | `AIFORSTUDY_MANIM_PYTHON` > 配置候选，默认本工作区 `.venv-manim-macos` / `.venv-manim-linux`；不借父目录环境 |
| 本地配音 | 非空显式路径配置 > 对应 `*_env` 指定的环境变量 |

配置及依赖路径的相对引用按选定工作区解析，外部绝对路径须显式指定。模块启动应安装本项目或设置本副本导入路径，不沿用其他副本的 `PYTHONPATH`。

## 依赖准备

1. Python 3.12：按根 README 安装 `requirements-python.txt` 和本项目，其版本对应 `requirements.lock` 的 `version_only`。锁中旧 `pinned_by_hash` 四包仅为历史来源证据，历史 `present` 不表示包内附带 wheel 或浏览器；源码不含离线安装源。源码默认 `.venv-linux`，其他解释器用 `AIFORSTUDY_PYTHON` 指定；缺失时退出码 2，不自动安装或回退。
2. 默认模型 `deepseek-account`：需要 macOS Harness 和用户授权的 `.secrets/deepseek-account`；其他 provider 须主动配置，不自动切换。参见 [账户配置](account-runtime.md)。
3. 新 PDF 使用 MinerU：需要远程解析时依次读取 `MINERU_API_TOKEN`、`MINERU_API_KEY`、`MINERU_TOKEN`，再读工作区 `.secrets/mineru.env`。已有解析须通过来源哈希检查，缺来源或凭据即阻断。
4. Manim：按 `requirements-manim.lock` 准备独立环境，可执行 `bash tools/manim_worker/install_manim_env.sh`。ffmpeg/ffprobe、TeX/dvisvgm、中文字体和沙箱须通过预检。解释器、worker、字体可显式只读共享；worker HOME、临时目录及字体/TeX/绘图库缓存归所属 scratch。
5. 浏览器：交付/播放验收经 CDP 控制真实 Chromium，Node 须支持内置 Fetch/WebSocket。`AIFS_BROWSER_NODE`、`AIFS_BROWSER_EXECUTABLE` 非空覆盖无效时阻断；无覆盖时 Node 用 PATH，Chromium 先查工作区 `.devtools/chrome/chrome-linux64/chrome`，再查 PATH。媒体截图及 `check-render` 另需 `package-lock.json` 声明的 Playwright：`AIFS_PLAYWRIGHT_MODULE` > `browser_acceptance.playwright_module` > 工作区 `node_modules/playwright`。缺依赖/沙箱无法启动为 blocked，不关闭沙箱或计为通过。
6. 默认 Qwen3-TTS：准备固定 MLX 音频原生环境、完整权重及逐文件真实 SHA 的 `verified_complete` 清单；设置 `AIFORSTUDY_TTS_PYTHON`、`AIFORSTUDY_TTS_MODEL_DIR`、`AIFORSTUDY_TTS_MODEL_MANIFEST`、`AIFORSTUDY_TTS_CACHE_DIR` 或显式配置。建议可写缓存 `.cache/narration-pcm`；PCM/HF/运行时缓存与临时请求均归 `cache_dir`。原生解释器和权重可显式只读共享；缓存身份和音频字节核验通过才能复用，缺模型或哈希改变不能用旧音频掩盖。详见 [配音说明](narration-providers.md)。

可选视频分析使用 `config/video-analysis.json`（参考 example 模板）。`AIFORSTUDY_VIDEO_ASR_PYTHON`、`AIFORSTUDY_VIDEO_ASR_MODEL`、`AIFORSTUDY_VIDEO_OCR_PYTHON`、`AIFORSTUDY_VIDEO_SAMPLE` 优先于对应配置；非空相对值按工作区解析，显式空值不回退配置。OCR 解释器未设时复用 ASR 环境。首次教材制作不需要此功能。

同一 GPU 的配音进程必须共享锁，默认 `~/.cache/aiforstudy/tts-gpu.lock`，可用 `AIFORSTUDY_TTS_LOCK_FILE` 统一覆盖，不按工作区拆锁。worker 并发取进程内活跃运行限额的最小值，退出后恢复其他活跃限额，不替换使用中的锁。

## 第一本教材与数据位置

先运行 `./aifs books --json`，干净源码应为 `books: []`。启动 `./aifs ui --port 8765 --open`，选择 PDF、可选书籍 ID/标题并“导入并登记”。导入仅复制源文件、登记摘要和目录，不调用模型或自动生成；重复 ID/文件名失败，不覆盖。

新 PDF 无目录时先选“全本”与“仅准备教材”，得到目录后再按范围计划/生成。CLI 同样先准备实际书籍 ID，再执行 `plan` / `run`。无默认教材，中文 ID 支持预览和书架。

| 数据 | 当前工作区内默认位置 |
|---|---|
| 原 PDF、导入记录 | `data/raw/`、`data/_migration/imports.json` |
| 登记、原始解析 | `config/books.json`、`data/parse/<book_id>/` |
| 正文/媒体/审核/临时生成/日志 | `data/books/<book_id>/runs/<run_id>/work/` 及同 run 的 state/events/execution 文件 |
| 准备复用指针 | `data/books/<book_id>/prepared/current.json`；仅接受当前书/工作区、来源及产物摘要匹配的结果 |
| 交付、预览 | 当前书 releases、运行诊断目录或显式输出；UI 检查所属运行与路径边界 |
| 配音缓存 | 显式 `cache_dir`，按输入及模型/worker/runtime 身份分键并核验字节 |

相同 book_id/unit_id 在不同工作区仍隔离路径与传输缓存。共享可写缓存须使用已有身份分键，不能拼接不同运行的 `result.json` 或路径指针。

## 复制与旧运行

源码复制保持空注册表，迁移旧运行须另行操作。外工作区 RunStore 不能直接交给当前引擎；旧 PDF 不按源码树猜位置，旧媒体绝对路径只映射当前 run 的对应目录。缺文件或哈希不符走恢复/阻断流程，不回读旧副本。

协议/实现变化可使旧缓存失效；未决派发与尝试账保留，不重置预算。旧图、准备上下文或无法证明身份的运行可拒绝续跑。迁移前保留记录，不批量改审核为通过。

源码打包使用明确清单，排除 `.git`、`.secrets`、`.env*`、登录态/Cookie、虚拟环境、`node_modules`、`.models`、`.cache`、教材/运行数据、`delivery`、`outputs` 和本机报告绝对路径。保留主程序使用的 `blocks` / `lib` / worker 资产、锁文件及模板，不能仅凭旧目录名删代码。

`tests/integration/test_animation_browser.py` 需要自备兼容 T07 媒体，通过 `AIFORSTUDY_ANIMATION_TEST_MEDIA` 指定，默认 `tests/fixtures/animation-t07`。源码不带历史验收视频，缺夹具须明确 blocked/失败，不计通过。
