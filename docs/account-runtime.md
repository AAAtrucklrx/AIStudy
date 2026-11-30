# 模型配置

模型与角色分配统一写在 [config/models.json](../config/models.json)（各角色可独立覆盖顶层配置）。缺凭据或服务不可达时会直接报错，不会自动切换模型或供应商。

## 1. DeepSeek API（当前默认）

适用于 Linux / macOS 通用环境：

```json
{
  "provider": "deepseek",
  "base_url": "https://api.deepseek.com",
  "api_key_ref": "env:DEEPSEEK_API_KEY",
  "secrets_file": ".secrets/deepseek.env"
}
```

- 密钥优先读环境变量 `DEEPSEEK_API_KEY`，未设置时读工作区 `.secrets/deepseek.env`。
- 如需全局覆盖接口地址，可设环境变量 `AIFORSTUDY_MODEL_BASE_URL`（仅作用于 `deepseek` 路由）。
- 默认角色分工：正文审核 `text_judge` 使用 `deepseek-v4-pro`，其余生成与视觉审核角色使用 `deepseek-flash`。

## 2. 本地兼容服务（`local-compatible`）

对接本地 OpenAI 兼容接口时，在 `models.json` 顶层或指定角色里配置：
- `"provider": "local-compatible"`
- 显式填写 `"base_url"` 与真实 `"model"` 名称
- 匿名无密钥访问仅允许本机回环地址（`127.0.0.1` / `localhost`）

## 3. macOS 账户桥（`deepseek-account`）

仅在装有 macOS `DeepSeek Harness.app` 的机器上可用：
- `"provider": "deepseek-account"`
- `"account_home"` 默认 `.secrets/deepseek-account`（不会自动读取 `~/.dsh`）
- `"harness_app"` 默认 `/Applications/DeepSeek Harness.app`

## 安全与缓存说明

- 密钥值不会写入日志、缓存键或交付物。
- 工作区路径和配置摘要参与缓存身份计算，不同工作区不会串用缓存。
