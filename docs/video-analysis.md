# 视频解析工作台（可选）

把本地教学视频转写并整理成带目录、公式、画面关键帧和时间跳转的讲义候选稿。此功能独立于 PDF 教材制作流程，不会自动并入教材（如需关联教材见 [本地视频证据](video-evidence.md)）。

## 使用方式

**1. 网页工作台**
```sh
./aifs ui --workspace /path/to/workspace --host 127.0.0.1 --port 18916
```
打开首页“解析教学视频”或访问 `/video`，上传本地视频（需含音视频流，默认上限 2 GiB / 4 小时）；完成后在 `/video-result.html?job=JOB_ID` 查看讲义并导出 Markdown/JSON。

**2. 命令行**
```sh
./.venv-linux/bin/python tools/analyze_video.py \
  --workspace /path/to/workspace \
  --source /path/to/video.mp4 \
  --title 课程标题
```
常用参数：`--sample`（使用配置的本地样例视频）、`--resume JOB_ID`（断点续跑）、`--reconcile JOB_ID`（重新校订并复审）。任务数据保存在 `data/video-analysis/`。

## 依赖说明

- **语音转写（ASR）**：默认需要本地 Qwen ASR 模型 + `mlx-audio`（Apple Silicon macOS）。
- **画面 OCR**：默认使用 Apple Vision OCR（需要 macOS + `clang`）。
- **视觉理解与讲义整理**：使用工作区 `config/models.json` 配置的大模型。
- 详细参数模板见 `config/video-analysis.example.json`，环境变量覆盖见 [环境配置](workspace-first-run.md)。
- 流程默认 20 秒窗口（2 秒重叠）转写并采样变化帧（上限 96 帧）；产出为候选稿，公式与关键前提仍需人工核对。
