#!/usr/bin/env bash
# Stage only Starry's distributable files. Applying is always explicit.
set -euo pipefail
deploy_host=${DEPLOY_HOST:-150.158.32.37}
deploy_user=${DEPLOY_USER:-ubuntu}
usage() {
    cat <<EOF
用法：bash server/deploy/deploy.sh [--dry-run | --apply]
目标：${deploy_user}@${deploy_host}，可用 DEPLOY_USER 与 DEPLOY_HOST 覆盖。
  1. rsync 同步 server/ 的 app、scripts、deploy、tests、README.md 和 requirements.txt 到 /opt/starry。
     排除 .env、data、.venv、__pycache__、.pytest_cache 和 test-artifacts。
  2. 检查既有 /opt/starry/.env，创建或更新 /opt/starry/.venv 并安装依赖。
  3. 备份和更新 Starry 的 systemd unit 与 Nginx 站点，运行 nginx -t。
  4. 重载 Nginx，重启 starry-backend，由远端 curl -fsS http://127.0.0.1:8100/api/health 验证。
无参数与 --dry-run 仅显示计划；只有 --apply 会连接目标。
EOF
}
if (( $# > 1 )); then usage >&2; exit 2; fi
case "${1:---dry-run}" in
    --help|-h|--dry-run) usage; exit 0 ;;
    --apply) ;;
    *) usage >&2; exit 2 ;;
esac

# Values are passed through ssh and rsync. Only plain SSH user/host names are accepted.
[[ $deploy_user =~ ^[a-zA-Z_][a-zA-Z0-9_-]*$ && $deploy_host =~ ^[a-zA-Z0-9][a-zA-Z0-9._-]*$ ]] || {
    echo 'DEPLOY_USER 或 DEPLOY_HOST 格式有误。' >&2; exit 2;
}
server_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
remote="$deploy_user@$deploy_host"
ssh_args=(-o BatchMode=yes -o ConnectTimeout=15)
stage=$(ssh "${ssh_args[@]}" "$remote" 'mktemp -d /tmp/starry-upload.XXXXXXXX')
[[ $stage =~ ^/tmp/starry-upload\.[A-Za-z0-9]{8}$ ]] || { echo '无法确认远端暂存路径。' >&2; exit 1; }
cleanup() { ssh "${ssh_args[@]}" "$remote" "rm -rf -- '$stage'" || true; }
trap cleanup EXIT

managed=(app scripts deploy tests README.md requirements.txt)
sources=()
for item in "${managed[@]}"; do sources+=("$server_root/$item"); done
rsync -az --safe-links -e 'ssh -o BatchMode=yes -o ConnectTimeout=15' \
    --exclude='.env' --exclude='.venv' --exclude='data/' --exclude='__pycache__/' \
    --exclude='.pytest_cache/' --exclude='*.pyc' --exclude='test-artifacts/' \
    "${sources[@]}" "$remote:$stage/"

runner='sudo -n bash'
if [[ $deploy_user == root ]]; then runner=bash; fi
ssh "${ssh_args[@]}" "$remote" "$runner -s -- '$stage'" <<'REMOTE'
set -euo pipefail
stage=$1
root=/opt/starry
unit=/etc/systemd/system/starry-backend.service
exec 9>/run/lock/starry-deploy.lock
flock -n 9 || { echo '另一个 Starry 部署正在进行。' >&2; exit 1; }
getent passwd ubuntu >/dev/null
for tool in rsync python3 nginx systemctl curl; do command -v "$tool" >/dev/null; done
[[ -s "$root/.env" ]] || { echo '请先按 deploy/.env.example 配置 /opt/starry/.env 并 chmod 600。' >&2; exit 1; }
[[ -s /etc/letsencrypt/live/starry/fullchain.pem && -s /etc/letsencrypt/live/starry/privkey.pem ]] || {
    echo '缺少 Starry 站点的 TLS 证书或私钥。' >&2; exit 1;
}
service_python="$root/.venv/bin/python"
if [[ ! -x $service_python ]]; then service_python=python3; fi
"$service_python" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else "Starry 需要 Python 3.10 或更新版本。")'

backup=$(mktemp -d /var/tmp/starry-rollback.XXXXXXXX)
trap 'rm -rf -- "$backup"' EXIT
nginx -T > "$backup/nginx.txt"
# Reuse the active Starry-only vhost even on hosts using sites-enabled.
# Refuse to replace a shared or ambiguous config; preserve other virtual hosts.
site=$(python3 - "$backup/nginx.txt" <<'PY'
import re
import sys
from pathlib import Path

domain = "starry.xn--fiqy8y78zk5k.com"
allowed = {domain, "starry.中科奶蛙.com"}
chunks = re.split(r"(?m)^# configuration file (.+):\s*$", Path(sys.argv[1]).read_text())
candidates = set()
for name, body in zip(chunks[1::2], chunks[2::2]):
    body = re.sub(r"(?m)#.*$", "", body)
    names = {word for directive in re.findall(r"\bserver_name\s+([^;]+);", body)
             for word in directive.split()}
    if not names.intersection(allowed):
        continue
    path = Path(name).resolve()
    if names - allowed or path.parent not in map(Path, ("/etc/nginx/conf.d", "/etc/nginx/sites-available", "/etc/nginx/sites-enabled")):
        sys.exit(f"Starry 与其它配置共用 {path}，请先将站点独立配置。")
    candidates.add(path)
if len(candidates) > 1:
    sys.exit("发现多个生效的 Starry Nginx 站点文件，请先合并。")
path = next(iter(candidates), Path("/etc/nginx/conf.d/starry.conf"))
if not candidates and (path.exists() or path.is_symlink()):
    sys.exit(f"{path} 已存在且未识别为 Starry 站点。")
print(path)
PY
)
rm -- "$backup/nginx.txt"
managed=(app scripts deploy tests README.md requirements.txt)
mkdir "$backup/code"
for item in "${managed[@]}" .venv; do
    if [[ -e "$root/$item" ]]; then cp -a --reflink=auto "$root/$item" "$backup/code/"; fi
done
if [[ -f $site ]]; then cp -p -- "$site" "$backup/site"; fi
if [[ -f $unit ]]; then cp -p -- "$unit" "$backup/unit"; fi
was_active=0
if systemctl is-active --quiet starry-backend; then was_active=1; fi
configs_changed=0
rollback() {
    status=$?
    trap - EXIT
    if ((status == 0)); then rm -rf -- "$backup"; return; fi
    set +e
    echo "部署失败，正在恢复 Starry；备份保留在 $backup。" >&2
    for item in "${managed[@]}" .venv; do
        rm -rf -- "$root/$item"
        if [[ -e "$backup/code/$item" ]]; then cp -a --reflink=auto "$backup/code/$item" "$root/"; fi
    done
    if ((configs_changed)); then
        if [[ -f "$backup/site" ]]; then cp -p -- "$backup/site" "$site"; else rm -f -- "$site"; fi
        if [[ -f "$backup/unit" ]]; then cp -p -- "$backup/unit" "$unit"; else rm -f -- "$unit"; fi
        systemctl daemon-reload
        nginx -t && systemctl reload nginx
        if ((was_active)); then systemctl restart starry-backend; else systemctl stop starry-backend; fi
    fi
    exit "$status"
}
trap rollback EXIT

if [[ ! -d /opt/starry-data ]]; then install -d -m 0755 -o ubuntu -g ubuntu /opt/starry-data; fi
for item in "${managed[@]}"; do
    if [[ -d "$stage/$item" ]]; then
        mkdir -p -- "$root/$item"
        rsync -a --delete --no-owner --no-group --chmod=D755,Fgo+r "$stage/$item/" "$root/$item/"
    else
        install -m 0644 "$stage/$item" "$root/$item"
    fi
done
if [[ ! -x "$root/.venv/bin/python" ]]; then python3 -m venv "$root/.venv"; fi
"$root/.venv/bin/python" -m pip install --disable-pip-version-check -r "$root/requirements.txt"
test -s "$root/.env"

configs_changed=1
install -m 0644 "$root/deploy/starry-backend.service" "$unit"
install -m 0644 "$root/deploy/starry.nginx.conf" "$site"
nginx -t
nginx -T > "$backup/nginx-after.txt"
# Check inclusion as well as syntax before restarting the live processes.
grep -Fq '/_internal_files/preview-generations/' "$backup/nginx-after.txt" || {
    echo "Nginx 尚未包含 $site，请检查 nginx.conf 的站点 include。" >&2; exit 1;
}
systemctl daemon-reload
systemctl reload nginx
systemctl restart starry-backend
curl -fsS --retry 12 --retry-delay 1 --retry-connrefused --max-time 5 http://127.0.0.1:8100/api/health
echo
systemctl enable starry-backend
REMOTE
