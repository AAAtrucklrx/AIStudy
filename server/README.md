# Starry 官网与在线书库

访客在首页浏览已上架的教材、在线阅读或下载桌面端。桌面书架使用 `/catalog.json`，检查更新使用 `/releases/latest.json`。在 `/admin` 输入管理员令牌即可管理书目、安装包和读者反馈。

## 本地运行

在仓库根目录执行：

```bash
python3.12 -m venv server/.venv
server/.venv/bin/pip install -r server/requirements.txt pytest httpx
STARRY_ADMIN_TOKEN=dev-token server/.venv/bin/uvicorn app.main:app --app-dir server --host 127.0.0.1 --port 8100
```

首页在 `http://127.0.0.1:8100/`。默认数据目录为 `server/data/`，也可设置 `STARRY_DATA_DIR`。数据库自动补齐旧书目的展示字段。已有 ZIP 首次打开时会核对登记的 SHA-256 并生成预览。上传整书或单章时会同步生成预览。整书中包含多个独立入口时，读者可在阅读页的顶栏切换章节。

## 部署到生产

从仓库根目录运行。先在本地查看计划，确认目标后执行部署：

```bash
bash server/deploy/deploy.sh --dry-run
DEPLOY_HOST=150.158.32.37 DEPLOY_USER=ubuntu bash server/deploy/deploy.sh --apply
```

首次部署前，目标机要能通过 SSH 登录，部署用户可用免交互 sudo 或 root。两端需有 rsync，远端需有 Python 3.10 或更新版本及 venv、systemd、Nginx 和 curl。为网站配置 DNS 与 HTTPS 证书，Nginx 配置使用 `/etc/letsencrypt/live/starry/`。在服务器按 [环境样例](deploy/.env.example) 配置 `/opt/starry/.env`，设置独立的 `STARRY_ADMIN_TOKEN`，权限设为 `600`。服务用户 `ubuntu` 需能写入 `/opt/starry-data`，Nginx 需能读取其中的安装包、教材包和预览资源。部署脚本保留站点密钥与书库数据，最后通过本机回环地址检查服务健康。

## 上传 0.1.1 安装包

在本地 Bash 中设置站点地址，并在提示后输入服务器已配置的令牌。CLI 从环境读取令牌。

```bash
export STARRY_SERVER_URL=https://starry.xn--fiqy8y78zk5k.com
read -rsp 'Starry 管理令牌：' STARRY_ADMIN_TOKEN
echo
export STARRY_ADMIN_TOKEN

python3 server/scripts/publish.py release desktop/release/AIStudy-Reader-0.1.1-x86_64.AppImage \
  --version 0.1.1 --platform linux-appimage --notes '白板阅读与 AI 伴学更新'
python3 server/scripts/publish.py release desktop/release/AIStudy-Reader-0.1.1-amd64.deb \
  --version 0.1.1 --platform linux-deb --notes '白板阅读与 AI 伴学更新'
```

Windows x64 安装包由 Windows 构建机在 `desktop/` 运行 `npm ci` 和 `npm run package:win` 生成。将实际产物放到发布机的 `desktop/release/` 后执行：

```bash
python3 server/scripts/publish.py release desktop/release/AIStudy-Reader-0.1.1-x64.exe \
  --version 0.1.1 --platform win-nsis --notes '白板阅读与 AI 伴学更新'
```

## 上传教材

以下示例会识别 `outputs/` 的章节目录，生成整书和单章 ZIP。每个阅读入口应同时有 `index.html` 和 `data/data.js`。先预览书名、章节和上传项，再上传为草稿。整书草稿会让同 ID 的现有书目下架；若该书已在线、需保持可读，请在本地服务验收草稿，再把确认可公开的交付推到生产。

```bash
book_args=(publish-all outputs --book-id linear-algebra-trial --version v1
          --title '线性代数选读' --subject '数学'
          --description '从向量运算到内积空间的选读讲义。' --cover-color '#274e3d')
python3 server/scripts/publish.py "${book_args[@]}" --draft --dry-run
python3 server/scripts/publish.py "${book_args[@]}" --draft
```

对已确认可公开的交付目录，使用相同命令并去掉 `--draft` 即可上架整书及各章。单独更新某章可用下列命令，书名和章节名可由交付数据推断，也可显式覆盖：

```bash
python3 server/scripts/publish.py book outputs/CH01-S03-latest \
  --book-id linear-algebra-trial --title '线性代数选读' --version v1 --chapter-id CH01 --draft
```

上传结束后 CLI 会核对服务端返回的 SHA-256。打开官网书库或 `/read/linear-algebra-trial` 验收已上架内容。管理后台能直接修改书名、简介、学科和封面主色。

## 验收

```bash
server/.venv/bin/pytest server/tests -q
(cd desktop && npm test)
bash -n server/deploy/deploy.sh
node server/scripts/check_site_ux.mjs
```

浏览器验收依赖仓库根目录安装的 Playwright（`npm ci`）和本地 Chromium，默认路径为 `.devtools/chrome/chrome-linux64/chrome`，也可设置 `AIFS_BROWSER_EXECUTABLE`。脚本启动临时服务并发布样例书和模拟安装包。五张 PNG 位于 `server/test-artifacts/site-review/`。
