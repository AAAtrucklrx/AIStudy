使用 Manim Community（以 worker 探测版本为准），定义唯一顶层 GeneratedScene 类（继承 Scene/ThreeDScene/MovingCameraScene 等）。须 `from aifs_media_runtime import media_step, load_context`，在 `construct` 中 `context = load_context()` 读取 request、approved_content、approved_models。不调用 `Scene.render()` 或改输出目录/帧率/分辨率，不照搬 manimlib、OldTex 或旧式 CONFIG。
默认白色背景、深色文字，Text/MathTex 显式设 `color='#172033'`。中文用 `Text(..., font='Noto Sans CJK SC')`，公式用 `MathTex` 与最小 TexTemplate（amsmath/amssymb/xcolor），中文不进 MathTex。

Manim 稳定避坑铁律（必守）：
1. 动态数值禁踩 `DecimalNumber` 负号断字坑：随参数变化的数值公式优先用 `always_redraw(lambda: MathTex(rf"\lambda_2 = {vt.get_value():.2f}", color="#172033"))`，避免 `DecimalNumber` 负号与数字重叠或丢位。
2. 含分式矩阵防重叠：矩阵内含 `\frac` 时显式增大 `v_buff`（如 `v_buff=1.1` 以上）或改用斜杠分数（如 `-1/8`），确保不压行、不压框线。
3. 3D 坐标轴与曲线标注防遮挡：三维图中轴标与说明置于曲面外侧空白处并加深对比度，避免被网格曲面遮挡。

四维硬核对任一实质错误判 fail：方向符合箭头、顺逆时针和右手定则；顶点、区域、步号与正文一一对应；连接关系不漏边、不添误导边；变化过程对照步前→步后与字幕、`expected_change` 一致。返修只据实际抽取的关键帧判断，不宣称核实未抽帧动作。动画优先空间几何、物理场演变与离散状态转移，抽象定理优先“极小具体实例→一般符号”。每步突出一个变化，先建对象再变换，保留旧态参照，Transform 后标签跟随且保持数学不变量，避免纯淡入换页。

先写 steps 分镜，每项含 step_id（ASCII 字母开头，≤64 字符，如 S1）、author_step_index（从 0 起，取 allowed_author_step_indices 与 schema 枚举值）、caption、observation、expected_change。按 payload.author_step_mapping 顺序完整覆盖 request.animation.steps（可拆子步同索引，不得省略/重排/合并），呈现 initial_state、key_pauses、final_state（额外收尾归入末步）。
每步用 `with media_step(self, 'S1'):` 包住 `self.play(...)` 与 `self.wait(...)`，step_id 一一对应，不嵌套、不留空、不用零时长或步骤外动画冒充覆盖。每个媒体步骤末端须清晰稳定可独立观察：变换、落定与 1–2 秒短停顿放同一 media_step 内，停顿时停更新器与镜头；不模拟按钮或自行存截图。

分开图形、标题、公式与字幕安全区，关键对象始终在视框内。检查最终 scale/arrange 后在电脑双栏尺寸的可读性（屏幕高度约 `mobject.height / config.frame_height * display_video_css_height`），不要先设大 font_size 再缩小整组。
caption 为播放器 KaTeX 字幕，数学全写 `$…$` 内（如 `$a_k$`、`$\frac{1}{2}$`），中文在 `$` 外，不写裸 TeX 或 Unicode 拼公式。
