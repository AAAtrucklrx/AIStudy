# AIStudy

把教材 PDF 转换成带讲解、配图、动画、交互练习和原文溯源的离线学习网页。CLI 和本地网页工作台共用一套引擎；前端是原生 JS/CSS，不需要打包；Node 仅用于前端与浏览器验收。

## 工作流

```text
PDF → parse → prepare → lesson → media / interaction / chapter_summary → build
```

先解析教材，再确定目录、分节原文和习题区。正文按目录顺序写审，已通过的概念供后续章节引用。每节正文完成后，媒体制作和交互验证可并行进行，完整章节的正文通过后，汇总四栏实战小结与符号表，最后拼装并验收离线阅读器。单节调试不生成章小结。小结被拒时仍可预览各节，`resume` 会在剩余预算内定点返修一稿并重新核对。图版本 11.0 的运行支持续跑，旧版本需新建运行。

如需整理未纳入正文的独立资料，可在 `config/execution.json` 中启用 `format_source_materials`。

阶段定义见 [graph.py](src/aiforstudy/pipeline/graph.py)。课程资料库、视频解析和视频证据均为可选功能。

## 快速启动

需要 **Python 3.12**。在项目根目录运行：

```sh
python3.12 -m venv .venv-linux
./.venv-linux/bin/python -m pip install -r requirements-python.txt
./.venv-linux/bin/python -m pip install --no-build-isolation -e .

./aifs books --json                 # 查看书架（干净目录为空）
./aifs capabilities --json          # 检查本地依赖和渲染能力
./aifs ui --port 8765 --open        # 启动本地工作台
```

**常用制作命令：**

```sh
# 1. 在 UI 中导入 PDF 并登记，首次先选“全本 / 仅准备教材”解析目录
# 2. 确认计划（只读，不花钱）
./aifs plan --book BOOK_ID --all --json
# 3. 正式运行（会调用真实模型与渲染）
./aifs run --book BOOK_ID --all --profile release --prepare ensure --parallel 1 --delivery chapter-html --json
# 4. 中断后续跑 / 单节预览
./aifs resume --run RUN_ID --json
./aifs preview --run RUN_ID --units UNIT_ID --json
```

> `plan` 和 `run` 可用 `--teaching-profile continuous-math` 选择教学档案。省略时沿用工作区默认值 `unspecified`。
>
> 运行模式：`release` 走真实模型；`replay` 只复用本地有效缓存；`smoke` 仅用本地替身跑流程。  
> `config/review_mode.json` 默认启用正文和成品审核。将 `review` 设为 `false` 可关闭实质审核，阶段仍会校验 JSON 通信格式。执行与预算策略见 `config/execution.json`。

## 代码地图

| 想改什么 | 位置（未注明均在 `src/aiforstudy/` 下） |
|---|---|
| CLI 与本地工作台 | `cli.py`、`ui/`、`resources/control-ui/` |
| 流程编排、调度、缓存与恢复 | `pipeline/`、`core/` |
| 正文生成、审核、数学、媒体与交互 | `blocks/` |
| 离线学习阅读器 | 根目录 `blocks/render/` 与 `src/aiforstudy/blocks/render/` |
| 模型与外部服务接入 | `providers/`、根目录 `config/` |
| 交付打包与书架 | `delivery/`、`shelf/`、`resources/shelf/` |
| 兼容适配与 Manim 渲染 worker | 根目录 `blocks/`、`lib/`、`tools/`（仍有调用，勿盲删） |

## 常用测试

```sh
# 架构与内容/媒体核心回归（推荐每次改动先跑）
./.venv-linux/bin/python -m pytest tests/test_balanced_content_review.py tests/test_media_code_execution.py tests/test_budget_production_limits.py tests/integration/test_graph_v10_smoke.py -q

# 全量 Python 回归
./.venv-linux/bin/python -m pytest -q

# Node UI 测试（需先 npm ci）
node --test tests/ui/teaching_projection.test.cjs tests/ui/reader_toc_hierarchy.test.cjs

# 构建 wheel 到工作区外
./.venv-linux/bin/python setup.py build --build-base /tmp/aifs-build bdist_wheel -d /tmp/aifs-wheel
```

## 专题文档

- [AGENTS.md](AGENTS.md)：AI 协作规则与开发红线
- [内容规范](AIforStudy-内容规范.md)：讲解、媒体、审核与返修标准
- [环境与工作区](docs/workspace-first-run.md)：Python、Manim、Chromium、凭据和数据目录说明
- [模型配置](docs/account-runtime.md)：DeepSeek API / 本地兼容服务 / macOS 账户桥
- [配音配置](docs/narration-providers.md)：配音开关与各 TTS 后端配置
- 可选扩展：[课程资料导入](docs/course-material-library.md) | [视频解析](docs/video-analysis.md) | [本地视频证据](docs/video-evidence.md)

> 打包与分发须保留 `examples/text-led-multiplication/multiplication.js` 和 `THIRD_PARTY_NOTICES/`。
