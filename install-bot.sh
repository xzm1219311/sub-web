#!/bin/bash
# sub-bot 一键安装（Debian/Ubuntu，root，幂等）。可在已装 sub-web 的机器上直接跑。
# BOT_TOKEN 可预先用环境变量传入: BOT_TOKEN=xxx bash install-bot.sh
set -e
APP_DIR=/opt/sub-web
ENV_FILE=/etc/sub-bot.env
WEB_ENV=/etc/sub-web.env
BASE="https://cdn.jsdelivr.net/gh/xzm1219311/sub-web@main"
RAW="https://raw.githubusercontent.com/xzm1219311/sub-web/main"

if [ "$(id -u)" != "0" ]; then echo "请用 root 运行"; exit 1; fi
command -v python3 >/dev/null 2>&1 || { apt-get update -y && apt-get install -y python3; }
command -v curl >/dev/null 2>&1 || { apt-get update -y && apt-get install -y curl ca-certificates; }

mkdir -p "$APP_DIR"
echo "下载 bot.py + app.py ..."
# jsDelivr 优先: raw.githubusercontent.com 没有 IPv6，IPv6-only 机器拉不到
for f in bot.py app.py; do
  curl -fsSL --max-time 60 "$BASE/$f" -o "$APP_DIR/$f" || curl -fsSL --max-time 60 "$RAW/$f" -o "$APP_DIR/$f"
done
python3 -m py_compile "$APP_DIR/bot.py" "$APP_DIR/app.py"

# 已有配置里读旧值（重复运行不丢 token/主人）
OLD_TOKEN=""; OLD_OWNER=""
if [ -f "$ENV_FILE" ]; then
  OLD_TOKEN=$(sed -n 's/^BOT_TOKEN=//p' "$ENV_FILE" | head -1)
  OLD_OWNER=$(sed -n 's/^OWNER_ID=//p' "$ENV_FILE" | head -1)
fi
TOKEN="${BOT_TOKEN:-$OLD_TOKEN}"
if [ -z "$TOKEN" ]; then
  echo "还没 BOT_TOKEN。先在 Telegram 里找 @BotFather 发 /newbot 建机器人，拿到 token。"
  printf "粘贴 BOT_TOKEN 后回车: "
  read -r TOKEN < /dev/tty
fi
case "$TOKEN" in
  *:* ) ;;
  * ) echo "token 格式不对（应形如 123456:ABC-DEF...），已中止"; exit 1 ;;
esac
OWNER="${OWNER_ID:-$OLD_OWNER}"

# 合并网页版已有密钥（如有），bot 与网页共用同一套签名密钥
KEY=""; SECRET=""
if [ -f "$WEB_ENV" ]; then
  KEY=$(sed -n 's/^SUBWEB_KEY=//p' "$WEB_ENV" | head -1)
  SECRET=$(sed -n 's/^SUBWEB_SECRET=//p' "$WEB_ENV" | head -1)
fi
{
  printf 'BOT_TOKEN=%s\n' "$TOKEN"
  [ -n "$OWNER" ] && printf 'OWNER_ID=%s\n' "$OWNER"
  [ -n "$KEY" ] && printf 'SUBWEB_KEY=%s\n' "$KEY"
  [ -n "$SECRET" ] && printf 'SUBWEB_SECRET=%s\n' "$SECRET"
  printf 'OWNER_FILE=%s/owner.json\n' "$APP_DIR"
} > "$ENV_FILE"
chmod 600 "$ENV_FILE"

cat > /etc/systemd/system/sub-bot.service <<'UNIT'
[Unit]
Description=sub-bot telegram subscription converter
After=network-online.target
Wants=network-online.target
[Service]
EnvironmentFile=/etc/sub-bot.env
WorkingDirectory=/opt/sub-web
ExecStart=/usr/bin/python3 /opt/sub-web/bot.py
Restart=always
RestartSec=3
MemoryMax=200M
NoNewPrivileges=true
PrivateTmp=true
[Install]
WantedBy=multi-user.target
UNIT

systemctl daemon-reload
systemctl enable sub-bot >/dev/null 2>&1 || true
systemctl restart sub-bot
sleep 2
echo "========================================"
if systemctl is-active --quiet sub-bot; then
  echo "sub-bot 已启动（长轮询，开机自启、崩溃重启）"
  journalctl -u sub-bot -n 3 --no-pager 2>/dev/null | tail -3 || true
  echo "下一步: 打开 Telegram 找你的机器人，发 /start 绑定主人，然后发订阅链接试转换。"
else
  echo "启动失败，看日志: journalctl -u sub-bot -n 50"
  echo "常见原因: BOT_TOKEN 填错。"
  exit 1
fi
echo "token 存在 $ENV_FILE（权限600），重复运行本脚本不会丢。"
echo "========================================"
