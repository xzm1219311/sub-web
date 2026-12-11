#!/bin/bash
# sub-web one-click install (Debian/Ubuntu, IPv6-only friendly, idempotent)
set -e
APP_DIR=/opt/sub-web
ENV_FILE=/etc/sub-web.env
CDN="https://cdn.jsdelivr.net/gh/xzm1219311/sub-web@main/app.py"
RAW="https://raw.githubusercontent.com/xzm1219311/sub-web/main/app.py"

if [ "$(id -u)" != "0" ]; then echo "请用 root 运行"; exit 1; fi
command -v python3 >/dev/null 2>&1 || { apt-get update -y && apt-get install -y python3; }
command -v curl >/dev/null 2>&1 || { apt-get update -y && apt-get install -y curl ca-certificates; }

mkdir -p "$APP_DIR"
echo "下载 app.py ..."
# jsDelivr first: raw.githubusercontent.com has no IPv6, unusable on IPv6-only VPS
curl -fsSL --max-time 60 "$CDN" -o "$APP_DIR/app.py" || curl -fsSL --max-time 60 "$RAW" -o "$APP_DIR/app.py"
python3 -m py_compile "$APP_DIR/app.py"

if [ ! -f "$ENV_FILE" ]; then
  KEY=$(python3 -c "import secrets;print(secrets.token_urlsafe(12))")
  SECRET=$(python3 -c "import secrets;print(secrets.token_urlsafe(24))")
  printf 'PORT=80\nSUBWEB_KEY=%s\nSUBWEB_SECRET=%s\n' "$KEY" "$SECRET" > "$ENV_FILE"
  chmod 600 "$ENV_FILE"
fi
# shellcheck disable=SC1090
. "$ENV_FILE"

cat > /etc/systemd/system/sub-web.service <<'UNIT'
[Unit]
Description=sub-web subscription converter
After=network-online.target
Wants=network-online.target
[Service]
EnvironmentFile=/etc/sub-web.env
ExecStart=/usr/bin/python3 /opt/sub-web/app.py
Restart=always
RestartSec=3
MemoryMax=300M
NoNewPrivileges=true
PrivateTmp=true
[Install]
WantedBy=multi-user.target
UNIT

systemctl daemon-reload
systemctl enable sub-web >/dev/null 2>&1 || true
systemctl restart sub-web
sleep 1
systemctl is-active --quiet sub-web && echo "服务已启动" || { echo "启动失败，看日志: journalctl -u sub-web -n 50"; exit 1; }

IP6=$(curl -6 -fsS --max-time 8 https://api64.ipify.org 2>/dev/null || hostname -I | tr ' ' '\n' | grep ':' | head -1 || true)
echo "========================================"
echo "安装完成！浏览器打开："
if [ -n "$IP6" ]; then echo "  http://[$IP6]/?key=$SUBWEB_KEY"; else echo "  http://<你的IPv6>/?key=$SUBWEB_KEY"; fi
echo "访问密钥: $SUBWEB_KEY （保存在 $ENV_FILE，重复运行本脚本不会变）"
echo "注意: 本机 IPv6-only，拉取 IPv4-only 的订阅源会失败，届时改粘贴订阅内容即可；节点本身由客户端直连，不受影响。"
echo "========================================"
