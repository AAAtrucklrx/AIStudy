# Starry 分发后台（AIStudy）

为 `starry.中科奶蛙.com`（`starry.xn--fiqy8y78zk5k.com`）提供轻量化动态后台：

- **公开读端**：
  - `GET /`：桌面端下载与书源引导页
  - `GET /catalog.json`：在线书源清单（与 [desktop/src/catalog.ts](../desktop/src/catalog.ts) 严格对齐）
  - `GET /packages/{book_id}/{version}/{filename}`：教材整书或章节 ZIP 下载
  - `GET /releases/latest.json`：桌面端最新版本清单
  - `GET /releases/{version}/{filename}`：桌面端安装包下载
  - `GET /api/health`：健康检查
- **受保护管理端**（`Authorization: Bearer <STARRY_ADMIN_TOKEN>`）：
  - `GET /admin`：极简管理页面（令牌存浏览器 `sessionStorage`，不落服务端 HTML）
  - `GET /api/admin/overview`
  - `POST /api/admin/books/upload` / `PATCH /api/admin/books/{book_id}` / `DELETE /api/admin/books/{book_id}`
  - `POST /api/admin/releases/upload` / `PATCH /api/admin/releases/{id}` / `DELETE /api/admin/releases/{id}`

## 本地运行与测试

```bash
python3 -m venv server/.venv
server/.venv/bin/pip install -r server/requirements.txt pytest httpx

# 运行测试
server/.venv/bin/pytest server/tests -q

# 本地启动
STARRY_ADMIN_TOKEN=dev-token server/.venv/bin/uvicorn app.main:app --app-dir server --host 127.0.0.1 --port 8100
```

## 本地一键发布

```bash
# 发布单章目录（自动打包 ZIP、校验 SHA-256 并上传）
python3 server/scripts/publish.py \
  --server https://starry.xn--fiqy8y78zk5k.com \
  --token "$STARRY_ADMIN_TOKEN" \
  book /path/to/CH01 \
  --book-id linear-algebra-trial --title 线性代数 --version v1 \
  --chapter-id CH01 --chapter-title 向量

# 发布桌面端安装包
python3 server/scripts/publish.py \
  --server https://starry.xn--fiqy8y78zk5k.com \
  --token "$STARRY_ADMIN_TOKEN" \
  release desktop/release/AIStudy-Reader-0.1.0-x86_64.AppImage \
  --version 0.1.0 --platform linux-appimage --notes "首次发布"
```

## 生产部署（`xiaowo-cloud` / `150.158.32.37`）

1. 在 DNS 处为 `starry.xn--fiqy8y78zk5k.com` 添加 `A` 记录指向 `150.158.32.37`。
2. 签发证书（使用服务器上现有 certbot）：
   ```bash
   sudo /opt/certbot/bin/certbot certonly --webroot -w /var/www/letsencrypt \
     --cert-name starry -d starry.xn--fiqy8y78zk5k.com
   ```
3. 将 `server/` 代码部署至 `/opt/starry`，数据目录建在 `/opt/starry-data`，按 [deploy/.env.example](deploy/.env.example) 创建 `/opt/starry/.env`（`chmod 600`）。
4. 安装 systemd 服务 [deploy/starry-backend.service](deploy/starry-backend.service)（监听 `127.0.0.1:8100`，内存上限 256 MB，与 `xiaowo-web` 隔离）和 Nginx 配置 [deploy/starry.nginx.conf](deploy/starry.nginx.conf)（通过 `X-Accel-Redirect` 由 Nginx 零拷贝直出大文件）。
