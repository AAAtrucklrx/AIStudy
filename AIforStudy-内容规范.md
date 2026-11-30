# AIforStudy 内容规范

这是面向开发的摘要，不再保存容易过期的策略导出、哈希或规则副本。实际行为以代码与运行绑定的审核模式为准：

- 模式：[config/review_mode.json](config/review_mode.json)、[core/review_mode.py](src/aiforstudy/core/review_mode.py)。当前默认 `balanced`；`full` 保留完整契约检查，`json_only` 不授予教学质量通过。
- 内容要求与模式分支：[content_policy.py](src/aiforstudy/blocks/content/content_policy.py)、[prompt.py](src/aiforstudy/blocks/content/prompt.py)、[公共提示词](src/aiforstudy/blocks/content/prompts/common.md)。运行时提示词属于程序资产，改动会影响模型行为与缓存身份。
- 返修与次数：[repair.py](src/aiforstudy/blocks/content/repair.py)、[config/execution.json](config/execution.json)。不从旧手册推导轮次或阻断条件。

## 教学与来源

1. **连续讲解。** 按教材顺序与读者先修组织问题、概念、条件和方法；保留本节全部定义、定理、性质及公式的必要条件和结论，不能用卡片堆叠、照抄或删减结论代替讲解。首次依赖处补足真正需要的先修，已讲内容简短回顾并链接。
2. **保留原件，允许勘误。** 来源题干、原解及来源字段按冻结记录保存；教学文字可等价重述、纠正明确识别或印刷错误。涉及数学含义时用既有 `corrections` 记录原式、改式、理由及来源，不擅自改变定义域或必要条件，不声称核对了未见页面；确有歧义时保留疑点。
3. **按需证明与举例。** 定义不强制附证明、额外例子或反例。正式证明和完整例题可选；提供时须有完整条件、逐步推导和实际依据，例题说明选法与可迁移方法，不能用“显然”“可得”代替关键步骤。程序内绑定不能代替读者讲解。
4. **区分习题资料与教学。** `exercise_regions` 只保留原书习题/答案，核对来源、范围和完整性；不拆题、求解或审核原答案数学正确性，也不能吞并理论/例题、冒充教学或媒体证据。
5. **自测按需提供。** 不要求每个目标加题。已有题目只考已教内容，题意、提示、答案和反馈一致；自动评分实际区分正确、错误和边界输入，覆盖每个错因分支。自我解释由读者自评，不宣称自动证明评分。

## 阅读与媒体

- 主线必要条件、结论、方法与直观解释默认可见；提供的证明和完整例题默认折叠，仍须完整。用现有 `teaching_evidence.reader_role` 区分 `main`、`proof`、`worked_example`，不要把主线一起收起。
- 首次概念核心就地可读；细解释、易错和直觉独立保存并在相关词句短链接复用。首次定理通过独立 `EXPLAIN` 段内嵌，后续按真实概念 ID 用 `CONCEPT` 复用；名称相同不等于同一来源。
- 面向读者的公式用 LaTeX，包括标题、图注和链接文字；新写行内公式用 `$…$`，独立公式用 `$$…$$`，JSON 只做一层反斜杠转义。内部字段名、工单与审核状态不进入教学正文。
- 作者同次提交 `content` 与并列 `media_requirements`：正文保存讲解，媒体需求说明对象、条件、位置、观察任务和教学收益。后续编译补技术规格；不另起一套需求决策。具体字段见 [author_requirements.py](src/aiforstudy/blocks/media/author_requirements.py)。
- 按实际理解收益选择图片与动画，不设配额；静态关系适合图片，连续变化或对应过程适合动画。媒体前有观察任务，后有解释；未制作不能宣称效果通过，也不能仅因此卡住正文。成品仍需审核，媒体不能代替已提供证明的推导。

## 审核与返修边界

| 场景 | 当前要求 |
|---|---|
| 默认 `balanced` | 阅读实际全文、来源和媒体需求，判断知识、遗漏、条件、推导及阅读组织；缺内部 ID、AST 或绑定本身不构成教学错误，不套用 `full` 的结构硬门。 |
| `full` 的数学契约 | 支持的可计算关系使用数学模型；同一教学主张可有多条关系，每条独立验证。CAS `fail` 不能被模型判断覆盖，`unknown/not_run` 保留原状态，不冒充计算通过。 |
| 容量与字段 | `full` 的内容容量常量在 `content_policy.py`，字段在 [content_contracts.py](src/aiforstudy/blocks/content/content_contracts.py)；文档不复制限额或完整 schema。 |
| 风格与缺失绑定 | 字数、句长、套话、类比频率及辅助定位缺项不直接证明知识错误；已有引用仍须真实，读者链接须对应正确内容。失败须指出实质问题和位置。 |
| 返修 | 以上一稿为底稿，只修明确反馈及必要关联，再返回完整 JSON；完整输出不等于全文重写。仅语法报错时保留正确数学内容，不顺便润色、重排或建模。 |
| 状态与交付 | 生成完成、结构可用、可预览和审核通过分别记录。返修耗尽不降低审核标准；保留 `fail/unknown` 的预览不等于正式批准，旧通过不能覆盖新内容或成品。 |

修改相关规则时同步核对作者、审核、返修与阅读器消费路径；不为摘要新增字段、模型调用或审核轮次。相关回归在 `tests/test_content_*`、`tests/test_balanced_*`、`tests/contracts/` 和 `tests/integration/`。
