# AIforStudy 内容规范

本文件说明正文生成、媒体配合与审核返修的核心要求。具体字段和限额以代码和配置为准：
- 审核模式：`config/review_mode.json`、`src/aiforstudy/core/review_mode.py`（默认 `balanced`；另有严格模式 `full` 和仅格式校验 `json_only`）
- 内容策略与提示词：`src/aiforstudy/blocks/content/content_policy.py`、`prompt.py`、`prompts/common.md`
- 返修次数与预算：`src/aiforstudy/blocks/content/repair.py`、`config/execution.json`

## 1. 讲解与来源

- **按教学逻辑连贯讲清楚**：顺着教材脉络讲清动机、定义、定理、条件、结论和方法，不靠卡片堆砌或照抄原文敷衍；缺先修时就地补足，讲过的内容简短回顾并加链接。
- **原文冻结，勘误留痕**：原书题干、原解和来源字段保持原样；讲解时可等价重述或纠正明显的 OCR/印刷错误，但涉及数学含义修改须记入 `corrections`，不擅自放宽条件或篡改定义域。
- **证明、例题与自测按需提供**：不强求每个知识点都配证明、例题或自测题；但只要给了证明或例题，步骤必须完整严谨，不能用“显然可得”糊弄。自测题只考已教内容，且提示、答案与自动判分一致。
- **区分习题区与正文**：`exercise_regions` 只忠实保留原书习题与原答案，不混入正文教学，也不擅自解题重算。

## 2. 阅读器与媒体

- **主线常显，细节折叠**：核心定义、定理、方法和直观解释默认可见（`main`）；较长的正式证明（`proof`）和完整例题（`worked_example`）默认折叠，通过 `teaching_evidence.reader_role` 区分。
- **概念复用**：首次出现把核心讲清，细化解释和易错点拆出复用；首次定理用 `EXPLAIN` 块内嵌，后续按真实概念 ID 用 `CONCEPT` 链接复用。
- **公式格式**：面向读者的公式一律用 LaTeX（行内 `$...$`、独立 `$$...$$`），JSON 中单层转义；内部字段名、工单号和审核状态不进正文。
- **正文与媒体同次规划**：作者一次同时输出 `content` 和 `media_requirements`（字段见 `src/aiforstudy/blocks/media/author_requirements.py`）。静态结构配图、动态过程做动画，不硬凑数量；媒体前给观察目标，媒体后给解释。

## 3. 审核与返修边界

- **`balanced`（默认）**：直接审读正文、原文来源和媒体需求，抓实质性的知识错误、漏条件、推导断层和结构问题；缺少内部 ID 或辅助绑定不算教学错误。
- **`full`（严格模式）**：额外启用数学契约与 CAS 计算校验；CAS 明确判错（`fail`）不能被大模型改判通过，`unknown` 保留原状态。
- **返修原则**：基于上一稿定点修改反馈问题再输出完整 JSON，不借机全文重写；纯格式/语法错误只修格式，不动已正确的数学内容。
- **状态独立**：生成完成、可预览、审核通过和可发布分开记录；返修次数耗尽可保留问题供预览，不强行改成通过。

相关回归测试：`tests/test_content_*`、`tests/test_balanced_*`、`tests/contracts/`、`tests/integration/`。
