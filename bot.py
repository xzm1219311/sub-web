#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""sub-bot: Telegram 版订阅转换。纯标准库长轮询，复用同目录 app.py 的转换核心。
服务器主动连 Telegram，适合 IPv6-only / 手机直连不到服务器的场景。
环境变量: BOT_TOKEN(必填) OWNER_ID(可选) OWNER_FILE(可选)
"""
import copy, html, json, os, re, sys, threading, time, urllib.error, urllib.parse, urllib.request, uuid
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import app as core  # collect / convert / relay_of / region_of

TOKEN = os.environ.get("BOT_TOKEN", "").strip()
OWNER_ID = os.environ.get("OWNER_ID", "").strip()
OWNER_FILE = os.environ.get("OWNER_FILE", os.path.join(os.path.dirname(os.path.abspath(__file__)), "owner.json"))
API = f"https://api.telegram.org/bot{TOKEN}"
MAX_TEXT = 3500          # 超过就发文件
MAX_DOC = 2 * 1024 * 1024

FORMATS = {"clash": ("Clash YAML", "sub.yaml"), "singbox": ("sing-box JSON", "sub.json"),
           "base64": ("通用 base64", "sub.txt"), "links": ("节点链接", "nodes.txt")}
REGION_ALIAS = {"US": "美国", "USA": "美国", "HK": "香港", "TW": "台湾", "JP": "日本", "SG": "新加坡",
                "KR": "韩国", "UK": "英国", "GB": "英国", "DE": "德国", "FR": "法国", "NL": "荷兰",
                "CA": "加拿大", "AU": "澳大利亚", "RU": "俄罗斯", "IN": "印度", "TR": "土耳其"}

lock = threading.Lock()
pending = {}    # chat_id -> {cfg, nodes, tgs, errors}
settings = {}   # chat_id -> {chain, regions, include, exclude, prefix}
owner = {"id": int(OWNER_ID) if OWNER_ID.isdigit() else None}

# ---------------- owner binding ----------------
def load_owner():
    if owner["id"] is not None:
        return
    try:
        with open(OWNER_FILE, encoding="utf-8") as f:
            owner["id"] = int(json.load(f)["owner_id"])
    except Exception:
        pass

def bind_owner(uid):
    owner["id"] = uid
    try:
        with open(OWNER_FILE, "w", encoding="utf-8") as f:
            json.dump({"owner_id": uid}, f)
        os.chmod(OWNER_FILE, 0o600)
    except Exception as e:
        print(f"保存主人绑定失败: {e}", flush=True)

def is_owner(uid):
    return owner["id"] is not None and uid == owner["id"]

# ---------------- Telegram API ----------------
def api(method, params=None, timeout=30):
    data = json.dumps(params or {}).encode()
    req = urllib.request.Request(f"{API}/{method}", data=data,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        j = json.loads(r.read().decode())
    if not j.get("ok"):
        raise RuntimeError(f"{method}: {j.get('description')}")
    return j.get("result")

def send(chat, text, buttons=None):
    p = {"chat_id": chat, "text": text, "parse_mode": "HTML",
         "disable_web_page_preview": True}
    if buttons:
        p["reply_markup"] = {"inline_keyboard": buttons}
    return api("sendMessage", p)

def send_doc(chat, filename, content, caption):
    boundary = "----subbot" + uuid.uuid4().hex
    body = b""
    for name, val in (("chat_id", str(chat)), ("caption", caption), ("parse_mode", "HTML")):
        body += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n"
                 f"{val}\r\n").encode()
    body += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"document\"; "
             f"filename=\"{filename}\"\r\nContent-Type: text/plain; charset=utf-8\r\n\r\n").encode()
    body += content.encode() + f"\r\n--{boundary}--\r\n".encode()
    req = urllib.request.Request(f"{API}/sendDocument", data=body,
                                 headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    with urllib.request.urlopen(req, timeout=60) as r:
        j = json.loads(r.read().decode())
    if not j.get("ok"):
        raise RuntimeError(f"sendDocument: {j.get('description')}")
    return j.get("result")

def download_file(file_id):
    info = api("getFile", {"file_id": file_id})
    url = f"https://api.telegram.org/file/bot{TOKEN}/{info['file_path']}"
    with urllib.request.urlopen(url, timeout=30) as r:
        data = r.read(MAX_DOC + 1)
    if len(data) > MAX_DOC:
        raise ValueError("文件过大")
    return data.decode("utf-8", "ignore")

# ---------------- conversion ----------------
def parse_input(text):
    """http(s) 链接当订阅源，其余当粘贴内容。"""
    urls = [u for u in re.findall(r"https?://[^\s<>\"']+", text)
            if "t.me/proxy" not in u and "telegram.me/proxy" not in u]
    rest = text
    for u in urls:
        rest = rest.replace(u, " ")
    return [u.rstrip("，。；、)") for u in urls], rest.strip()

def stats_text(nodes, tgs, relay=None):
    protos = Counter(n["type"] for n in nodes)
    regions = Counter(core.region_of(n["name"]) for n in nodes)
    s = f"共 <b>{len(nodes)}</b> 个节点"
    if protos:
        s += "（" + "、".join(f"{k}×{v}" for k, v in protos.most_common()) + "）"
    if regions:
        s += "\n地区：" + "、".join(f"{k}×{v}" for k, v in regions.most_common())
    if relay:
        s += f"\n链式中转：{html.escape(relay)}"
    if tgs:
        s += f"\n另有 {len(tgs)} 个 TG 代理链接"
    return s

def format_buttons():
    return [[{"text": "Clash", "callback_data": "fmt:clash"},
             {"text": "sing-box", "callback_data": "fmt:singbox"}],
            [{"text": "通用 base64", "callback_data": "fmt:base64"},
             {"text": "节点链接", "callback_data": "fmt:links"}],
            [{"text": "🗑 清除本次", "callback_data": "clear"}]]

HELP = ("🔀 <b>订阅转换机器人</b>\n\n"
        "直接发给我：\n"
        "• 订阅链接（可多个，一条消息里一起发，自动合并）\n"
        "• 粘贴的节点链接 / Clash YAML / sing-box JSON / base64 订阅\n"
        "• 订阅文件（.txt/.yaml/.json 附件）\n"
        "然后点按钮选输出格式，短的发文本、长的发文件。\n\n"
        "可选设置（发文字即可，对之后每次转换生效）：\n"
        "• <code>链式 关键词</code> 设置中转节点；<code>链式 关</code> 取消\n"
        "• <code>地区 美国</code> 或 <code>地区 US</code> 只留该地区；<code>地区 全部</code> 取消\n"
        "• <code>包含 关键词</code> / <code>排除 关键词</code> 按名称筛选\n"
        "• <code>前缀 [自建] </code> 节点名前缀\n"
        "• <code>清除设置</code> 全部恢复默认\n\n"
        "/help 帮助 · /settings 查看设置 · /clear 清除本次输入\n"
        "注意：服务器 IPv6-only，拉不到只有 IPv4 的订阅源时改粘贴内容。")

def settings_text(chat):
    st = settings.get(chat) or {}
    if not st:
        return "当前无特殊设置（全部节点、不链式）。"
    lines = []
    if st.get("chain"): lines.append(f"链式中转关键词：{st['chain']}")
    if st.get("regions"): lines.append("地区：" + "、".join(st["regions"]))
    if st.get("include"): lines.append(f"包含：{st['include']}")
    if st.get("exclude"): lines.append(f"排除：{st['exclude']}")
    if st.get("prefix"): lines.append(f"前缀：{st['prefix']}")
    return "当前设置：\n" + "\n".join(lines) if lines else "当前无特殊设置。"

def handle_setting(chat, text):
    """命中设置指令返回回复文本，否则 None。"""
    m = re.match(r"^(链式|地区|包含|排除|前缀)\s+(.+)$", text.strip(), re.S)
    if text.strip() in ("清除设置", "重置设置"):
        settings.pop(chat, None)
        return "✅ 设置已清除。"
    if not m:
        return None
    key, val = m.group(1), m.group(2).strip()
    st = settings.setdefault(chat, {})
    off = val in ("关", "全部", "无", "取消", "off")
    if key == "链式":
        if off: st.pop("chain", None); return "✅ 链式已关。"
        st["chain"] = val; return f"✅ 链式中转关键词：{html.escape(val)}（其余节点走它落地）"
    if key == "地区":
        if off: st.pop("regions", None); return "✅ 地区筛选已取消。"
        regs = []
        for part in re.split(r"[\s,，、]+", val):
            if not part: continue
            r = REGION_ALIAS.get(part.upper(), part)
            if r not in regs: regs.append(r)
        st["regions"] = regs
        return "✅ 只留地区：" + "、".join(regs)
    field = {"包含": "include", "排除": "exclude", "前缀": "prefix"}[key]
    if off:
        st.pop(field, None); return f"✅ {key}已取消。"
    st[field] = val
    return f"✅ {key}：{html.escape(val)}"

def do_convert_input(chat, text):
    sources, rest = parse_input(text)
    cfg = {"sources": sources, "text": rest, "dedupe": True}
    cfg.update(settings.get(chat) or {})
    send(chat, "⏳ 解析中…" + (f"（拉取 {len(sources)} 个订阅）" if sources else ""))
    nodes, tgs, errors = core.collect(cfg)
    if not nodes and not tgs:
        msg = "❌ 没解析到节点。"
        if errors:
            msg += "\n" + "\n".join("⚠️ " + html.escape(e) for e in errors)
        msg += "\n检查链接/内容，或改粘贴订阅内容试试。发 /help 看用法。"
        send(chat, msg)
        return
    with lock:
        pending[chat] = {"cfg": cfg, "nodes": nodes, "tgs": tgs, "errors": errors}
    relay = core.relay_of(nodes, cfg)
    msg = stats_text(nodes, tgs, relay)
    if cfg.get("chain") and not relay:
        msg += f"\n⚠️ 没找到含「{html.escape(cfg['chain'])}」的中转节点，本次不链式。"
    if errors:
        msg += "\n" + "\n".join("⚠️ " + html.escape(e) for e in errors)
    msg += "\n\n选输出格式："
    send(chat, msg, format_buttons())

def do_output(chat, fmt):
    with lock:
        item = pending.get(chat)
    if not item:
        send(chat, "本次输入已清除，重新发订阅链接或内容给我。")
        return
    nodes, tgs, cfg = item["nodes"], item["tgs"], item["cfg"]
    if not nodes:
        send(chat, "没有节点可转换。" + ("\nTG 代理链接：\n" + "\n".join(t["link"] for t in tgs) if tgs else ""))
        return
    relay = core.relay_of(nodes, cfg)
    out = core.convert(copy.deepcopy(nodes), fmt, relay)
    label, filename = FORMATS[fmt]
    caption = f"{label} · " + stats_text(nodes, tgs, relay)
    if len(out) <= MAX_TEXT:
        send(chat, caption + f"\n<pre>{html.escape(out)}</pre>")
    else:
        send_doc(chat, filename, out, caption[:1000])
    if tgs:
        send(chat, "TG 代理（一键打开）：\n" + "\n".join(html.escape(t["link"]) for t in tgs))

# ---------------- update handling ----------------
def handle_message(msg):
    chat = msg["chat"]["id"]
    uid = (msg.get("from") or {}).get("id")
    text = (msg.get("text") or "").strip()
    if text.startswith("/start"):
        if owner["id"] is None and uid:
            bind_owner(uid)
            send(chat, "✅ 已绑定你为主人，之后只响应你。\n\n" + HELP)
        elif is_owner(uid):
            send(chat, HELP)
        else:
            send(chat, "这个机器人已有主人，不对外开放。")
        return
    if not is_owner(uid):
        return  # 非主人静默忽略
    try:
        if text.startswith("/help"):
            send(chat, HELP)
        elif text.startswith("/settings"):
            send(chat, settings_text(chat))
        elif text.startswith("/clear"):
            with lock: pending.pop(chat, None)
            send(chat, "✅ 本次输入已清除。")
        elif msg.get("document"):
            content = download_file(msg["document"]["file_id"])
            do_convert_input(chat, content)
        elif text:
            reply = handle_setting(chat, text)
            if reply:
                send(chat, reply)
            else:
                do_convert_input(chat, text)
    except Exception as e:
        print(f"handle_message error: {e}", flush=True)
        try: send(chat, f"❌ 出错：{html.escape(str(e))}")
        except Exception: pass

def handle_callback(cb):
    uid = (cb.get("from") or {}).get("id")
    chat = cb["message"]["chat"]["id"]
    data = cb.get("data") or ""
    try:
        api("answerCallbackQuery", {"callback_query_id": cb["id"]})
    except Exception:
        pass
    if not is_owner(uid):
        return
    try:
        if data.startswith("fmt:"):
            do_output(chat, data[4:])
        elif data == "clear":
            with lock: pending.pop(chat, None)
            send(chat, "✅ 本次输入已清除。")
    except Exception as e:
        print(f"handle_callback error: {e}", flush=True)
        try: send(chat, f"❌ 出错：{html.escape(str(e))}")
        except Exception: pass

def main():
    if not TOKEN:
        print("缺少 BOT_TOKEN 环境变量", flush=True)
        sys.exit(1)
    load_owner()
    me = api("getMe")
    print(f"sub-bot 启动: @{me.get('username')} owner={'已绑定' if owner['id'] else '未绑定(等第一个/start)'}", flush=True)
    offset = None
    while True:
        try:
            params = {"timeout": 50, "allowed_updates": ["message", "callback_query"]}
            if offset is not None:
                params["offset"] = offset
            updates = api("getUpdates", params, timeout=70) or []
            for u in updates:
                offset = u["update_id"] + 1
                if "message" in u:
                    threading.Thread(target=handle_message, args=(u["message"],), daemon=True).start()
                elif "callback_query" in u:
                    threading.Thread(target=handle_callback, args=(u["callback_query"],), daemon=True).start()
        except urllib.error.HTTPError as e:
            if e.code == 401:
                print("BOT_TOKEN 无效(401)，退出", flush=True)
                sys.exit(1)
            print(f"getUpdates HTTP {e.code}，5秒后重试", flush=True)
            time.sleep(5)
        except Exception as e:
            print(f"getUpdates error: {e}，5秒后重试", flush=True)
            time.sleep(5)

if __name__ == "__main__":
    main()
