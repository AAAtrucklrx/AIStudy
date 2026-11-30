# 本地视频证据

证据须明确指定课程和单元，`course_id` 必须与目标书一致。仅依赖 PATH 中的 `ffmpeg`、`ffprobe`，不需要模型、网络或下载。仓库根目录使用项目 Python 执行：

```sh
PYTHONPATH=src python tools/video_evidence.py validate /path/to/manifest.json
PYTHONPATH=src python tools/video_evidence.py import /path/to/manifest.json /path/to/bundles
PYTHONPATH=src python tools/video_evidence.py attach /path/to/manifest.json /path/to/parse --course-id BOOK_ID --unit-id UNIT_ID
PYTHONPATH=src python tools/video_evidence.py project /path/to/bundles/FINGERPRINT /path/to/empty-view --course-id BOOK_ID
PYTHONPATH=src python tools/video_evidence.py extract /path/to/video.mp4 /path/to/empty-output --start 710 --end 730
```

`attach` 校验并复制资产为只读内容寻址包，更新 parse 的单元索引。正文以 `video_observation` 引用已定位观察，绑定清单路径、SHA-256 和 JSON pointer；包哈希进入来源上下文，文件哈希进入运行输入。Reader 重建时复制包与回看页，来源变更会使已有快照校验失败。只读权限防误改，哈希检测更改；无时间定位记录不能当作可定位来源。

清单的 `schema_version` 为字符串 `"1.0"`，必须包含：

- `course_id`、`media_id`、`duration_seconds`、`width`、`height` 和视频流 `time_base`。
- `files`：唯一 `id`、相对 `path`、`sha256`。
- `observations`：唯一 `id`、`source_id`、源秒 `start`/`end`、`evidence_ids`，可选像素 `bbox: [x0,y0,x1,y1]`。未定位时两端均为 null；候选、原始文件和核查材料保留类别与链接。

可选 `streams` 的 index、codec_type、codec_name、time_base 须匹配 ffprobe。相对路径须留在清单目录内，文件哈希与实际视频流验证通过才发布。拒绝 `host_verified: true`；`model_status` 仅为模型自报。

`extract` 在空目录保存窗口、首帧、存在时的 16 kHz 单声道音频和 `extraction.json`。回执含源哈希、请求范围、命令、退出状态、错误及结果哈希；失败后换空目录重试。输出重置时间轴，请求时间不代表精确帧 PTS。原始识别与模型输出须另存，短窗/全时长选择均不证明完整语义理解。
