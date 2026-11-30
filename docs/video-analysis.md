# 视频解析工作台

运行 `aifs ui --workspace /path/to/workspace --host 127.0.0.1 --port 18916`，打开首页“解析教学视频”或 `/video`。支持上传本地视频、使用显式配置的本地样例；不提供原片或网站链接下载。

ASR 和 OCR 在本机运行，关键帧及识别文字交给工作区模型做视觉理解、连续讲义、全片校订和独立文本审核。默认 ASR 需要本地 Qwen 模型及 mlx-audio；Apple Vision OCR 需要 macOS 和 clang，首次编译本机识别器。模型账号、依赖和 `AIFORSTUDY_VIDEO_*` 路径配置见 [首次运行说明](workspace-first-run.md)；其余参数见 `config/video-analysis.example.json`。失败不回退到预写讲义或旧人工结果。

CLI 共用持久服务：

```sh
python tools/analyze_video.py --workspace /path/to/workspace \
  --source /path/to/video.mp4 --title 课程标题
```

`--sample` 使用配置的原片，`--resume JOB_ID` 恢复，`--reconcile JOB_ID` 重新校订并独立复审。任务在 `data/video-analysis/jobs/`，上传来源在 `data/video-analysis/uploads/`；浏览器只提交来源 ID，任意本地路径仅供 CLI 导入。

输入须有视频和音频流，默认最大 2 GiB、4 小时。流程提取完整音轨，以 20 秒/2 秒重叠窗口转写；默认每 20 秒采样并补充变化帧，总上限 96，长视频调整间隔。采样时间不是精确帧 PTS；完整处理时长不等于逐句逐帧语义正确。结果仍为候选稿，公式、数字、负号和前提冲突须核对。

`/video-result.html?job=JOB_ID` 展示讲义/目录、逐窗转写、画面文字与模型解释、公式、待核实项及时间跳转。原图和模型回应保留，可导出 Markdown/JSON、下载原片。播放器使用纯画面与独立 WebAudio 输出；1 倍速保持原声，倍速改变音高。

上传、提交、取消和恢复受工作台同源与启动令牌保护。新任务/恢复绑定视频、配置、权重、运行时、传输及代码身份，已完成阶段须经文件哈希核验才复用。取消终止并回收子进程；服务重启留下的识别进程在窗口/帧边界读取取消文件，释放锁前保持“正在取消”。

此功能独立于 PDF 的 MinerU 准备，不使 PDF 缺失准备时静默回退 OCR。视频不自动归入教材，课程证据须 [明确绑定](video-evidence.md)。
