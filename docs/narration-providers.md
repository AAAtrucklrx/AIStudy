# 配音供应商与时间记录

工作区 `config/narration.json` 默认启用 `local-qwen`；`enabled: false` 关闭新制作配音，不影响已有书、MP4 或字幕。生产入口为 `render_generated_code` → `configured_backend` → `prepare_step_audio`，旧 `narrate_animation(..., backend=...)` 仍支持。Edge 仅在显式选择 `backend: edge-tts` 时使用。

## 本地 Qwen

当前 worker 固定 Apple Silicon 的 `mlx-audio==0.6.5` 原生环境。设置 `AIFORSTUDY_TTS_MODEL_DIR`、`AIFORSTUDY_TTS_MODEL_MANIFEST`、`AIFORSTUDY_TTS_PYTHON`、`AIFORSTUDY_TTS_CACHE_DIR`，或对应配置 `model_dir`、`model_manifest`、`python`、`cache_dir`。解释器虚拟环境的符号链接须保留。路径优先级、可写缓存归属与首次准备见 [首次运行说明](workspace-first-run.md)。

模型清单须提供 `repo`、不可变 `revision`、`status: verified_complete` 及逐文件 SHA-256。加载前逐项重算哈希，禁用 Hub 网络并使用 `trust_remote_code=False`；不自动安装依赖、下载权重或切换在线/系统配音。缺文件、哈希不符、输出达到 token 上限或 PCM 无效均失败。权重不随源码或交付打包。

自动模式以 `-m aiforstudy.blocks.media.local_speech_worker` 启动包内 worker，缓存未命中时生成并验证音频。有效命中无需等待 GPU，损坏的已完成条目直接失败。未命中时先取得共享 GPU 锁再检查缓存；锁规则见首次运行说明。默认锁等待和 worker 超时均为 900 秒。取消覆盖音频步骤、锁等待和模型通信；先终止进程组并回收 worker，再释放锁，后续步骤不启动。

也可独立执行 `tools/local_speech_worker.py`，显式传入 `--model-dir`、`--model-manifest`、`--corpus`、`--cache-dir`、`--output-config`，生成供 `local-cache` 使用的配置。语料为含 `records` 的 JSON，每项含 `id` 和 `comparison_spoken_text`。`config/narration-local.example.json` 只是引用模板，不能充当已验证身份。

缓存身份包含精确口语、模型/分词器文件哈希、版本、固定 Serena 音色、seed、指令、token 上限、流式选项和原生运行时。每项保留原始 float WAV、PCM16 WAV、文字、身份、采样数与哈希，包装时再次核验。动画资源/编译缓存还绑定模型清单及适配器源码；相关变化不会失效无关绘图或审核身份。

Serena 是模型自带音色，不是克隆。本地输出没有对齐时间；技术检查或 ASR 一致不能证明自然度、数学发音正确或人工听审完成，应保留同稿试听证据。

## 付费适配器

以下描述仓库实现。MiniMax 与 ElevenLabs 仅有离线传输夹具验证，未经联网合成或听审，不据此声称音质、术语发音或句内动画改善。

MiniMax 配置（替换为账户可用音色）：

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
  "pronunciation_dict": {"tone": []}
}
```

适配器请求 `POST https://api.minimax.io/v1/t2a_v2`，使用非流式、hex WAV、24 kHz 单声道，检查 `base_resp.status_code` 和完成状态。`tone` 为 `original/replacement` 字符串数组；词典内容及版本计入缓存。`volume` 为 `(0, 10]`，`pitch` 为 `[-12, 12]` 整数。单段须少于 10000 字符。`subtitle_file` 单独下载，不转发认证头；毫秒除以 1000，无字符偏移时保留未知，不推算逐字时间。

ElevenLabs 配置：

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

词典最多三项且须固定版本，例如：

```json
[{"pronunciation_dictionary_id": "YOUR_DICTIONARY_ID", "version_id": "PINNED_VERSION_ID"}]
```

适配器以 `xi-api-key` 认证，请求 `POST /v1/text-to-speech/{voice}/with-timestamps?output_format=wav_24000`，发送 `model_id=eleven_v4`、`language_code=zh`，解码 `audio_base64` 为 WAV。原始与归一化字符对齐分轨保存，时间单位为秒；不支持速度/风格控制。

`token_env` 仅保存外部环境变量名，密钥由启动进程提供，不写入 JSON、教材或缓存身份；缺值报配置错误并阻断，不换供应商、不读任意密钥文件、不自动创建词典或音色。可选 `endpoint` 必须为 HTTPS，无认证信息或查询参数：MiniMax 使用完整请求 URL，Eleven 使用 `/v1/text-to-speech` 基址。拒绝 `stream: true` 与 `word_streaming`；累计字幕流尚未实现。

## 文字审核与时间消费

旧 `caption`、`observation`、`narration_text` 继续有效；`display_markdown` 用作显示字幕，`director_notes` 保留但标记 `direction_status: not_applied`，不会被朗读或自动执行。编辑调用方可提供审定口语：

```json
{
  "step_id": "residue",
  "caption": "留数",
  "display_markdown": "$a_{-1}$",
  "canonical_spoken_text": "a下标负一，也就是负一次方项的系数。",
  "spoken_review": {"status": "approved", "reviewer": "实际审稿人"},
  "director_notes": "强调负号；本适配器不自动执行此备注。"
}
```

审定口语原样送出，不再经 LaTeX 启发式改写；`spoken_review` 是调用方声明，并非系统证明。模型 schema 与 full/balanced/json_only 响应检查均禁止新生成自行添加审定字段。技术修复仅按唯一 `step_id` 从宿主原稿恢复，且关联的口语、标题、观察和显示文字须不变。旧稿标记 `legacy_unreviewed`，合成成功不赋予审核。

`prepare_step_audio` 从实际 PCM 帧数记录 `sample_count`、`sample_rate`、时长、音频 SHA-256 及供应商独立对齐轨道。损坏/截断 WAV、非有限或越界时间、不等长字符数组均失败。生产 `_animation_resources` 将宿主核验的步骤起点写入 `timeline`，再发布并哈希 `source/narration.json`；旧片再配音也记录重排后的起点。`alignment` 使用分段音频时钟，`timeline` 使用成片时钟。

按 Python Unicode 码点、含头不含尾的偏移查询回执：

```python
import json
from aiforstudy.blocks.media.narration import narration_anchor
receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
cue = narration_anchor(receipt, step_id="residue", text_start=0, text_end=5,
                       expected_text="a下标负一")
```

仅当文字范围与供应商真实边界一致时返回 `aligned` 和视频秒数；文字不符、重复身份、缺偏移/全局时钟均返回 `unresolved`，不推测、不将归一化下标套入原稿、不在句级字幕中插值。播放器仍按整步字幕/MP4 时钟播放，尚未实现词句到数学对象/镜头动作的绑定或逐词高亮。

## 缓存与验证

供应商身份包含 provider/model/voice、协议、端点哈希、选项及词典；脚本身份包含口语、审定、显示文字和导演备注。上层动画缓存纳入 `config/narration.json` 和适配器源码。固定渲染自检关闭旁白，真实制作读取正常配置。

从源码目录运行离线测试（合成音调仅作测试数据）：

```sh
python -m pytest tests/test_narration_providers.py tests/test_narration.py \
  tests/test_natural_narration.py tests/test_auto_local_narration.py \
  tests/test_local_narration.py tests/test_media_code_dependencies.py \
  tests/test_media_code_contracts.py -q
```
