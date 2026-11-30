# 本地视频证据（可选）

将本地视频片段和观察记录打包成只读、可校验哈希的证据包，挂接到指定教材单元供正文引用和阅读器回看。仅依赖 `PATH` 中的 `ffmpeg` / `ffprobe`，无需模型或联网。

## 常用命令

```sh
# 1. 校验清单格式与文件哈希
PYTHONPATH=src ./.venv-linux/bin/python tools/video_evidence.py validate /path/to/manifest.json

# 2. 打包为内容寻址的只读证据包
PYTHONPATH=src ./.venv-linux/bin/python tools/video_evidence.py import /path/to/manifest.json /path/to/bundles

# 3. 挂接到指定教材单元（course_id 须与目标 BOOK_ID 一致）
PYTHONPATH=src ./.venv-linux/bin/python tools/video_evidence.py attach /path/to/manifest.json /path/to/parse --course-id BOOK_ID --unit-id UNIT_ID

# 4. 导出静态回看页
PYTHONPATH=src ./.venv-linux/bin/python tools/video_evidence.py project /path/to/bundles/FINGERPRINT /path/to/empty-view --course-id BOOK_ID

# 5. 按时间段裁切视频片段与首帧到空目录（失败后换空目录重试）
PYTHONPATH=src ./.venv-linux/bin/python tools/video_evidence.py extract /path/to/video.mp4 /path/to/empty-output --start 710 --end 730
```

## 清单（`manifest.json`）必需字段

- `schema_version`：固定字符串 `"1.0"`
- 基础元信息：`course_id`、`media_id`、`duration_seconds`、`width`、`height`、`time_base`
- `files`：每项含唯一 `id`、清单目录内的相对 `path`、`sha256`
- `observations`：每项含唯一 `id`、`source_id`、`start`/`end`（秒，未定位则均为 `null`）、`evidence_ids`，可选像素框 `bbox: [x0, y0, x1, y1]`
- 可选 `streams` 须与 `ffprobe` 输出一致；清单中不可自填 `host_verified: true`。

> 挂接后阅读器重建会自动带上证据包和回看页；源文件或清单变更会导致既有快照哈希校验失败。
