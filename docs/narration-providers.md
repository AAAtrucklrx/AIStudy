# 配音配置

动画旁白配置在 [config/narration.json](../config/narration.json)。当前 Linux 默认 `"enabled": false`（关闭新配音，不影响已有音频和字幕）。

## 可选后端

### 1. 关闭配音（Linux 默认）
```json
{
  "enabled": false,
  "backend": "local-qwen"
}
```

### 2. Edge TTS（免费在线）
显式设置 `"enabled": true` 和 `"backend": "edge-tts"` 即可使用。

### 3. MiniMax（付费 API）
```json
{
  "enabled": true,
  "backend": "minimax",
  "model": "speech-2.8-hd",
  "voice": "YOUR_MINIMAX_VOICE_ID",
  "token_env": "MINIMAX_API_KEY",
  "speed": 1.0,
  "volume": 1.0,
  "pitch": 0,
  "subtitle_type": "word",
  "dictionary_revision": "my-glossary-v1",
  "pronunciation_dict": { "tone": [] }
}
```
- 接口：`POST https://api.minimax.io/v1/t2a_v2`（24 kHz 单声道 WAV，单段 < 10000 字）。
- 密钥通过环境变量 `MINIMAX_API_KEY` 传入，不写进配置文件。

### 4. ElevenLabs（付费 API）
```json
{
  "enabled": true,
  "backend": "elevenlabs",
  "model": "eleven_v4",
  "voice": "YOUR_ELEVEN_VOICE_ID",
  "token_env": "ELEVENLABS_API_KEY",
  "pronunciation_dictionary_locators": []
}
```
- 密钥通过环境变量 `ELEVENLABS_API_KEY` 传入；词典最多 3 项且需固定 `version_id`。
- 如需自定义接口地址，可用 `endpoint`（仅支持 HTTPS，不支持流式）。

### 5. 本地 Qwen3-TTS（仅限 Apple Silicon macOS）
固定使用 `mlx-audio==0.6.5`（Serena 音色，不支持 Linux），需配齐以下环境变量或对应配置字段：
- `AIFORSTUDY_TTS_PYTHON`：MLX 原生 Python 环境
- `AIFORSTUDY_TTS_MODEL_DIR` / `AIFORSTUDY_TTS_MODEL_MANIFEST`：权重目录及 `status: verified_complete` 的逐文件 SHA-256 清单
- `AIFORSTUDY_TTS_CACHE_DIR`：可写缓存目录（建议 `.cache/narration-pcm`）
- `AIFORSTUDY_TTS_LOCK_FILE`：同 GPU 共享互斥锁（默认 `~/.cache/aiforstudy/tts-gpu.lock`）

## 口语稿、缓存与测试

- 审定口语稿字段为 `canonical_spoken_text`（带 `spoken_review` 标记）时按原稿朗读；`display_markdown` 仅用于显示字幕，`director_notes` 不会被朗读。
- 音频缓存按口语文本、后端参数、词典和模型哈希分键，每次复用前核验 WAV 完整性。
- 离线回归测试：
```sh
./.venv-linux/bin/python -m pytest \
  tests/test_narration_providers.py tests/test_narration.py \
  tests/test_natural_narration.py tests/test_auto_local_narration.py \
  tests/test_local_narration.py tests/test_media_code_dependencies.py \
  tests/test_media_code_contracts.py -q
```
