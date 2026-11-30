# 模型账户配置

`config/models.json` 默认使用 `deepseek-account`：作者与视觉角色为 Flash，正文审核为 Pro。具体模型、思考强度、输出额度和重试设置以配置为准。源码不含已鉴权账户；离线测试不能证明远端额度、可用性或真实制作已通过。

账户桥需要 macOS、用户安装的 DeepSeek Harness 和自行授权的账号。`account_home` 默认 `.secrets/deepseek-account`，`harness_app` 默认 `/Applications/DeepSeek Harness.app`，两者均可按角色覆盖。不会从 `~/.dsh`、继承的 `DSH_HOME` 或其他目录自动选择/复制登录态。缺少运行环境或鉴权会明确失败，不切换账户、供应商或返回模拟结果；SDK 升级后应重跑契约检查。

API 用户可选择 `provider: deepseek`，配置自己的 `base_url` 和 `api_key_ref: env:NAME`；可用 `secrets_file` 指定凭据文件。环境变量、角色覆盖与工作区路径规则见 [首次运行说明](workspace-first-run.md)。`AIFORSTUDY_MODEL_BASE_URL` 是 deepseek HTTP 的全局覆盖，诊断会标明来源；需要各工作区独立 URL 时不要设置它。历史 HTTP 配置样例保留在 `tests/fixtures/legacy-models-http.json`，不含密钥。

本地兼容服务须显式选择 `provider: local-compatible`、真实模型名和 `base_url`；匿名访问只允许 loopback。端点未启动会失败。

凭据值不进入日志和缓存身份；工作区及配置引用摘要参与传输身份，阻止跨工作区误用缓存。实际调用记录供应商用量与终止状态。新构建需要自身的审核记录，不能沿用旧交付的通过结论。
