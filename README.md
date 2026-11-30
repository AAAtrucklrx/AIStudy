# AIStudy

把教材 PDF 转成带讲解、图片、动画、交互和可追溯来源的离线学习页面。Python CLI 与本地工作台共用同一引擎，前端使用原生 JS/CSS，无需打包器；Node 用于验收。

```text
PDF → MinerU → 目录与正文来源 → 全书概念索引
    → 正文与媒体需求 → 正文审核/返修 → 媒体制作/成片审核
    → 交互验证 → 阅读器 → 交付验收
```

阶段与依赖以 [graph.py](src/aiforstudy/pipeline/graph.py) 为准。课程资料、视频解析和视频证据是可选功能。

## 启动与制作

需要 Python 3.12；在项目根目录执行：

```sh
python3.12 -m venv .venv-linux
./.venv-linux/bin/python -m pip install -r requirements-python.txt
./.venv-linux/bin/python -m pip install --no-build-isolation -e .
./aifs books --json
./aifs ui --port 8765 --open
```

首次书籍列表为空。在 UI 选择 PDF，点击“导入并登记”，再以“全本 / 仅准备教材”取得目录，随后选择生成范围。源码不附教材、历史运行、账号、模型权重或原生环境。

默认模型账户桥与本地 Qwen3-TTS 需要额外的 macOS 原生环境；新 PDF 解析需要 MinerU 凭据，媒体与浏览器验收也有独立依赖。UI 能启动不代表制作能力已就绪。先按 [首次运行说明](docs/workspace-first-run.md) 配置，再检查能力：

```sh
./aifs capabilities --json
./aifs plan --book BOOK_ID --all --json
./aifs run --book BOOK_ID --all --profile release --prepare ensure --parallel 1 --delivery chapter-html --json
./aifs resume --run RUN_ID --json
./aifs preview --run RUN_ID --units UNIT_ID --json
```

替换示例中的书籍、运行和单元 ID。`plan` 只读；`release` 可调用真实服务；`replay` 仅复用可验证缓存，缺项阻断；`smoke` 使用受控替身。后两者不代表正式交付。

默认审核模式为 `balanced`。生成完成、可预览、审核通过和 `release_ready` 是不同状态；退出码 0 不等于正式发布。返修耗尽后可以保留问题交付预览，不能把 `fail/unknown` 改成通过。内容标准见 [内容规范](AIforStudy-内容规范.md)，模型与执行策略分别以 `config/models.json`、`config/execution.json` 为准。

## 开发入口

| 要修改的内容 | 主要入口（未注明时相对 `src/aiforstudy/`） |
|---|---|
| 命令、工作台 | `cli.py`、`ui/`、`resources/control-ui/` |
| 阶段、调度、恢复与缓存 | `pipeline/`；工作区与来源身份在 `core/` |
| 正文、审核、数学、媒体与交互 | `blocks/` 下对应模块 |
| 学习阅读器 | 根目录 `blocks/render/`，以及 `src/aiforstudy/blocks/render/` |
| 模型与外部服务 | `providers/`、根目录 `config/` |
| 交付与书架 | `delivery/`、`shelf/`、`resources/shelf/` |
| 兼容适配与原生 worker | 根目录 `blocks/`、`lib/`、`tools/`，仍有运行或测试消费者 |

从 [AGENTS.md](AGENTS.md) 读取协作约定和开发 prompt 格式，再按任务查专题：[工作区](docs/workspace-first-run.md)、[模型账户](docs/account-runtime.md)、[配音](docs/narration-providers.md)、[课程资料](docs/course-material-library.md)、[视频解析](docs/video-analysis.md)、[视频证据](docs/video-evidence.md)。

## 验证

```sh
# 内容与媒体协议回归
./.venv-linux/bin/python -m pytest tests/test_author_media_requirements.py tests/test_content_prompt_v4.py tests/test_media_plan_stage.py -q
# Python 回归（conftest 提供进程内网络保护）
./.venv-linux/bin/python -m pytest -q
# Node 测试：先 npm ci，并准备所需浏览器
node --test tests/ui/*.test.cjs
# 构建到工作区外
./.venv-linux/bin/python setup.py build --build-base /tmp/aifs-build bdist_wheel -d /tmp/aifs-wheel
```

按改动选相关测试；离线替身只能验证程序行为，不能证明真实模型教学质量。原生/浏览器用例可能缺依赖或夹具，须分别记录失败、跳过和未运行。`tools/verify_code_media_e2e.py` 的默认 drawing 夹具仍用已不支持的新生成 matplotlib，不能以其单测代替整链验收；`--live-media` 会调用真实模型。

依赖安装与历史锁文件含义见首次运行说明。阅读器依赖 `examples/text-led-multiplication/multiplication.js`；第三方许可在 `THIRD_PARTY_NOTICES/`，均须随分发保留。
