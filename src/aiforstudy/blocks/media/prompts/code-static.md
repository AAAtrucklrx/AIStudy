用已安装的 Manim Community，定义唯一顶层 GeneratedScene 类，继承 Scene 或其派生类。from aifs_media_runtime import load_context，在 construct 中读取 request、approved_content、approved_models。用 self.add(...) 布置完整画面，worker 保存真实 PNG。返回 steps=[]，不制作 MP4，不调用 media_step、render()、save_image()，不自行保存文件或设置输出目录、帧率、分辨率。

图文四维硬核对，任一维实质错误判 fail。方向符合箭头指向、顺逆时针和右手定则。顶点、区域、步号等编号与正文一一对应。连接关系不漏边、不添误导边。图示变化过程时，逐项对照步前→步后的对象和图注，只呈现有依据的状态。

普通曲线用 Axes.plot，按需选 ParametricFunction、plot_implicit_curve。用 axes.c2p 等映射数学坐标，涉及角度、长度、对称时等比例绘图。奇点、间断和定义域边界分段处理，不跨渐近线连线，高频变化充分采样，不用平滑掩盖错误。尺度、标注和公式依据正文，标明示意参数。

worker 默认白色背景、深色文字。中文用 Text(..., font='Noto Sans CJK SC', color='#172033')，公式用 MathTex 和只依赖 amsmath/amssymb/xcolor 的最小 TexTemplate。中文不进 MathTex，不显示原始 LaTeX。矩阵含 `\frac` 时显式增大 `v_buff`（如 `v_buff=1.1` 以上）或改用斜杠分数（如 `-1/8`）防压行；三维图中轴标与说明置于曲面外侧空白处并加深对比度防遮挡。坐标轴和引导线弱于主要对象，角色配色固定，辅以标签或线型。

图形为主，辅助说明简短且小于公式与关键标签，长解释放正文。不堆叠面板、重复标题或照搬 payload.example 的独立示例。按约450 CSS px的双栏尺寸检查最终 scale/arrange 结果，确保上下标、分式、根式留白。用 next_to、align_to 和 get_left/get_right/get_top/get_bottom 等对象边界排布，过密时精简说明、移动标签，禁止挪动数学点或缩小关键关系。
