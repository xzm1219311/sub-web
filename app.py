#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""sub-web: single-file subscription converter. Stdlib only.
Formats in : Clash YAML / sing-box JSON / base64 subscription / node links
             (vmess vless trojan ss ssr hysteria2 tuic socks5, TG proxy links)
Formats out: Clash YAML / sing-box JSON / base64 / link list / chain config
"""
import base64, hashlib, hmac, json, os, re, secrets, ssl, sys, urllib.parse, urllib.request, zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(os.environ.get("PORT", "80"))
KEY = os.environ.get("SUBWEB_KEY", "")
SECRET = os.environ.get("SUBWEB_SECRET", "") or KEY or "sub-web-local"
MAX_BODY = 8 * 1024 * 1024
MAX_FETCH = 6 * 1024 * 1024

# ---------------- helpers ----------------
def b64d(s):
    s = s.strip().replace("-", "+").replace("_", "/")
    s += "=" * (-len(s) % 4)
    return base64.b64decode(s)

def b64e(b):
    if isinstance(b, str): b = b.encode()
    return base64.b64encode(b).decode()

def try_b64_text(s):
    try:
        t = b64d(re.sub(r"\s+", "", s)).decode("utf-8", "strict")
        return t if ("://" in t or "proxies" in t or "outbounds" in t) else None
    except Exception:
        return None

def q(s):  # yaml scalar
    return json.dumps(str(s), ensure_ascii=False)

def truthy(v):
    return v is True or str(v).lower() in ("true", "1", "yes")

REGIONS = {
    "香港": ["香港", "hong kong", "hk", "🇭🇰"], "台湾": ["台湾", "taiwan", "tw", "🇹🇼"],
    "日本": ["日本", "japan", "jp", "tokyo", "osaka", "🇯🇵"], "新加坡": ["新加坡", "singapore", "sg", "🇸🇬"],
    "美国": ["美国", "united states", "usa", "us", "los angeles", "san jose", "new york", "🇺🇸"],
    "韩国": ["韩国", "korea", "kr", "seoul", "🇰🇷"], "英国": ["英国", "united kingdom", "uk", "london", "🇬🇧"],
    "德国": ["德国", "germany", "de", "frankfurt", "🇩🇪"], "法国": ["法国", "france", "fr", "paris", "🇫🇷"],
    "荷兰": ["荷兰", "netherlands", "nl", "amsterdam", "🇳🇱"], "加拿大": ["加拿大", "canada", "ca", "🇨🇦"],
    "澳大利亚": ["澳大利亚", "australia", "au", "sydney", "🇦🇺"], "俄罗斯": ["俄罗斯", "russia", "ru", "🇷🇺"],
    "印度": ["印度", "india", "in", "🇮🇳"], "土耳其": ["土耳其", "turkey", "tr", "🇹🇷"],
}
def region_of(name):
    low = name.lower()
    for r, kws in REGIONS.items():
        for k in kws:
            if k in low: return r
    return "其他"

# ---------------- mini YAML (subset: maps/lists/scalars/flow) ----------------
def _scalar(s):
    s = s.strip()
    if s == "" or s in ("~", "null"): return None
    if s.startswith("{") and s.endswith("}"): return _flow(s)
    if s.startswith("[") and s.endswith("]"):
        inner = s[1:-1].strip()
        return [_scalar(x) for x in _split_flow(inner)] if inner else []
    if (s[0] == '"' and s[-1] == '"') or (s[0] == "'" and s[-1] == "'"):
        try: return json.loads(s) if s[0] == '"' else s[1:-1].replace("''", "'")
        except Exception: return s[1:-1]
    if s.lower() in ("true", "false"): return s.lower() == "true"
    try: return int(s)
    except Exception: pass
    try: return float(s)
    except Exception: return s

def _split_flow(s):
    out, cur, depth, quote = [], "", 0, None
    for ch in s:
        if quote:
            cur += ch
            if ch == quote: quote = None
        elif ch in "\"'": quote = ch; cur += ch
        elif ch in "[{": depth += 1; cur += ch
        elif ch in "]}": depth -= 1; cur += ch
        elif ch == "," and depth == 0: out.append(cur); cur = ""
        else: cur += ch
    if cur.strip(): out.append(cur)
    return out

def _flow(s):
    inner = s[1:-1].strip(); d = {}
    if not inner: return d
    for part in _split_flow(inner):
        if ":" in part:
            k, v = part.split(":", 1)
            d[k.strip().strip("\"'")] = _scalar(v)
    return d

def parse_yaml(text):
    lines = []
    for raw in text.splitlines():
        if not raw.strip() or raw.lstrip().startswith("#"): continue
        indent = len(raw) - len(raw.lstrip(" "))
        lines.append((indent, raw.strip()))
    pos = [0]
    def parse_block(indent):
        if pos[0] >= len(lines): return None
        if lines[pos[0]][1].startswith("- ") or lines[pos[0]][1] == "-":
            arr = []
            while pos[0] < len(lines) and lines[pos[0]][0] == indent and (lines[pos[0]][1].startswith("- ") or lines[pos[0]][1] == "-"):
                content = lines[pos[0]][1][1:].strip()
                if content == "":
                    pos[0] += 1
                    arr.append(parse_block(lines[pos[0]][0]) if pos[0] < len(lines) else None)
                elif ":" in content and not content.startswith(("{", "[", '"', "'")):
                    # inline first key of a map; rewrite as virtual line
                    lines[pos[0]] = (indent + 2, content)
                    arr.append(parse_block(indent + 2))
                else:
                    arr.append(_scalar(content)); pos[0] += 1
            return arr
        d = {}
        while pos[0] < len(lines) and lines[pos[0]][0] == indent and not lines[pos[0]][1].startswith("- "):
            line = lines[pos[0]][1]; pos[0] += 1
            if ":" not in line: continue
            k, v = line.split(":", 1); k = k.strip().strip("\"'"); v = v.strip()
            if v == "":
                if pos[0] < len(lines) and lines[pos[0]][0] > indent:
                    d[k] = parse_block(lines[pos[0]][0])
                elif pos[0] < len(lines) and lines[pos[0]][0] == indent and lines[pos[0]][1].startswith("- "):
                    d[k] = parse_block(indent)
                else: d[k] = None
            else:
                d[k] = _scalar(v)
        return d
    return parse_block(lines[0][0]) if lines else None

# ---------------- node model ----------------
# node: dict(name,type,server,port,uuid,password,cipher,tls,sni,network,path,host,
#            grpc_service,flow,reality_pbk,reality_sid,alpn,insecure,udp,obfs,obfs_password,extra)
def mk(name, typ, server, port, **kw):
    n = {"name": name or f"{typ}-{server}", "type": typ, "server": str(server), "port": int(port or 0)}
    n.update(kw); return n

def parse_link(link):
    link = link.strip()
    low = link.lower()
    # Telegram MTProto proxy -> preserved separately
    m = re.match(r"(?:https?://t\.me/|tg://)proxy\?(.+)", link, re.I)
    if m:
        qs = urllib.parse.parse_qs(m.group(1))
        return {"tg": {"server": qs.get("server", [""])[0], "port": qs.get("port", [""])[0],
                       "secret": qs.get("secret", [""])[0], "link": link}}
    try:
        if low.startswith("vmess://"):
            j = json.loads(b64d(link[8:]).decode())
            net = j.get("net", "tcp")
            return mk(j.get("ps"), "vmess", j.get("add"), j.get("port"), uuid=j.get("id"),
                      cipher=j.get("scy", "auto"), alter_id=int(j.get("aid") or 0),
                      tls=(j.get("tls") == "tls"), sni=j.get("sni") or j.get("host"),
                      network=net, path=j.get("path"), host=j.get("host"),
                      grpc_service=j.get("path") if net == "grpc" else None, udp=True)
        if low.startswith(("vless://", "trojan://", "hysteria2://", "hy2://", "tuic://", "socks5://", "socks://")):
            u = urllib.parse.urlparse(link)
            qs = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
            name = urllib.parse.unquote(u.fragment) if u.fragment else None
            scheme = u.scheme.lower()
            if scheme in ("socks5", "socks"):
                return mk(name, "socks5", u.hostname, u.port or 1080,
                          username=urllib.parse.unquote(u.username or "") or None,
                          password=urllib.parse.unquote(u.password or "") or None, udp=True)
            if scheme == "trojan":
                return mk(name, "trojan", u.hostname, u.port or 443,
                          password=urllib.parse.unquote(u.username or ""), tls=True,
                          sni=qs.get("sni") or qs.get("peer"), network=qs.get("type", "tcp"),
                          path=qs.get("path"), host=qs.get("host"),
                          grpc_service=qs.get("serviceName"), insecure=truthy(qs.get("allowInsecure")), udp=True)
            if scheme in ("hysteria2", "hy2"):
                return mk(name, "hysteria2", u.hostname, u.port or 443,
                          password=urllib.parse.unquote(u.username or ""), tls=True,
                          sni=qs.get("sni"), obfs=qs.get("obfs"), obfs_password=qs.get("obfs-password"),
                          insecure=truthy(qs.get("insecure")), alpn=qs.get("alpn"), udp=True)
            if scheme == "tuic":
                return mk(name, "tuic", u.hostname, u.port or 443,
                          uuid=urllib.parse.unquote(u.username or ""),
                          password=urllib.parse.unquote(u.password or ""), tls=True,
                          sni=qs.get("sni"), alpn=qs.get("alpn"),
                          congestion=qs.get("congestion_control"), insecure=truthy(qs.get("allow_insecure")), udp=True)
            # vless
            sec = qs.get("security", "")
            return mk(name, "vless", u.hostname, u.port or 443,
                      uuid=urllib.parse.unquote(u.username or ""), tls=sec in ("tls", "reality"),
                      sni=qs.get("sni"), network=qs.get("type", "tcp"), path=qs.get("path"),
                      host=qs.get("host"), grpc_service=qs.get("serviceName"),
                      flow=qs.get("flow"), reality_pbk=qs.get("pbk"), reality_sid=qs.get("sid"),
                      fp=qs.get("fp"), insecure=truthy(qs.get("allowInsecure")), udp=True)
        if low.startswith("ss://"):
            rest = link[5:]; name = None
            if "#" in rest:
                rest, frag = rest.split("#", 1); name = urllib.parse.unquote(frag)
            plugin = None
            if "?" in rest:
                rest, query = rest.split("?", 1)
                plugin = urllib.parse.parse_qs(query).get("plugin", [None])[0]
            if "@" in rest:
                userinfo, hostport = rest.rsplit("@", 1)
                try: userinfo = b64d(userinfo).decode()
                except Exception: userinfo = urllib.parse.unquote(userinfo)
                cipher, password = userinfo.split(":", 1)
            else:
                dec = b64d(rest).decode()
                m2 = re.match(r"(.+?):(.+)@(.+):(\d+)$", dec)
                cipher, password, hostport = m2.group(1), m2.group(2), m2.group(3) + ":" + m2.group(4)
            host, port = hostport.rsplit(":", 1)
            return mk(name, "ss", host.strip("[]"), int(port), cipher=cipher, password=password,
                      plugin=plugin, udp=True)
        if low.startswith("ssr://"):
            dec = b64d(link[6:]).decode()
            main, _, query = dec.partition("/?")
            parts = main.split(":")
            qs = {k: (b64d(v).decode("utf-8", "ignore") if v else "") for k, v in
                  (p.split("=", 1) + [""] for p in query.split("&") if p)}
            return mk(qs.get("remarks"), "ssr", parts[0], int(parts[1]), cipher=parts[3],
                      password=b64d(parts[5]).decode("utf-8", "ignore"), protocol=parts[2],
                      obfs=parts[4], protocol_param=qs.get("protoparam"), obfs_param=qs.get("obfsparam"), udp=True)
    except Exception:
        return None
    return None

def node_from_clash(p):
    if not isinstance(p, dict) or not p.get("server"): return None
    typ = str(p.get("type", "")).lower()
    typ = {"shadowsocks": "ss", "socks": "socks5", "hy2": "hysteria2"}.get(typ, typ)
    ws = p.get("ws-opts") or {}; grpc = p.get("grpc-opts") or {}; reality = p.get("reality-opts") or {}
    headers = ws.get("headers") or {}
    return mk(p.get("name"), typ, p.get("server"), p.get("port"), uuid=p.get("uuid"),
              password=p.get("password"), cipher=p.get("cipher"), alter_id=p.get("alterId"),
              tls=truthy(p.get("tls")) or typ in ("trojan", "hysteria2", "tuic"),
              sni=p.get("servername") or p.get("sni"), network=p.get("network", "tcp"),
              path=ws.get("path"), host=headers.get("Host") or headers.get("host"),
              grpc_service=grpc.get("grpc-service-name"), flow=p.get("flow"),
              reality_pbk=reality.get("public-key"), reality_sid=reality.get("short-id"),
              fp=p.get("client-fingerprint"), insecure=truthy(p.get("skip-cert-verify")),
              alpn=",".join(p["alpn"]) if isinstance(p.get("alpn"), list) else p.get("alpn"),
              obfs=p.get("obfs"), obfs_password=p.get("obfs-password"),
              protocol=p.get("protocol"), protocol_param=p.get("protocol-param"),
              obfs_param=p.get("obfs-param"), plugin=p.get("plugin"),
              username=p.get("username"), congestion=p.get("congestion-controller"),
              udp=truthy(p.get("udp", True)))

def node_from_singbox(o):
    if not isinstance(o, dict) or not o.get("server"): return None
    typ = str(o.get("type", "")).lower()
    if typ in ("selector", "urltest", "direct", "block", "dns"): return None
    typ = {"shadowsocks": "ss", "socks": "socks5"}.get(typ, typ)
    tls = o.get("tls") or {}; reality = tls.get("reality") or {}
    tr = o.get("transport") or {}; headers = tr.get("headers") or {}
    return mk(o.get("tag"), typ, o.get("server"), o.get("server_port"), uuid=o.get("uuid"),
              password=o.get("password"), cipher=o.get("method"), alter_id=o.get("alter_id"),
              tls=bool(tls.get("enabled")) or typ in ("trojan", "hysteria2", "tuic"),
              sni=tls.get("server_name"), network=tr.get("type", "tcp"), path=tr.get("path"),
              host=headers.get("Host") or headers.get("host"), grpc_service=tr.get("service_name"),
              flow=o.get("flow"), reality_pbk=reality.get("public_key"), reality_sid=reality.get("short_id"),
              fp=(tls.get("utls") or {}).get("fingerprint"), insecure=truthy(tls.get("insecure")),
              alpn=",".join(tls["alpn"]) if isinstance(tls.get("alpn"), list) else tls.get("alpn"),
              obfs=(o.get("obfs") or {}).get("type") if isinstance(o.get("obfs"), dict) else o.get("obfs"),
              obfs_password=(o.get("obfs") or {}).get("password") if isinstance(o.get("obfs"), dict) else None,
              username=o.get("username"), congestion=o.get("congestion_control"), udp=True)

def parse_content(text, nodes, tgs, depth=0):
    if depth > 3 or not text: return
    text = text.strip()
    if not text: return
    # JSON (sing-box)
    if text.startswith("{"):
        try:
            j = json.loads(text)
            for o in j.get("outbounds", []):
                n = node_from_singbox(o)
                if n: nodes.append(n)
            if nodes: return
        except Exception: pass
    # Clash YAML
    if "proxies:" in text or text.startswith("proxies"):
        try:
            y = parse_yaml(text)
            if isinstance(y, dict) and isinstance(y.get("proxies"), list):
                for p in y["proxies"]:
                    n = node_from_clash(p)
                    if n: nodes.append(n)
                if nodes: return
        except Exception: pass
    # lines of links
    got = False
    for line in re.split(r"[\r\n]+", text):
        line = line.strip().strip(",")
        if "://" in line:
            r = parse_link(line)
            if r and "tg" in r: tgs.append(r["tg"]); got = True
            elif r: nodes.append(r); got = True
    if got: return
    # base64 subscription
    dec = try_b64_text(text)
    if dec: parse_content(dec, nodes, tgs, depth + 1)

# ---------------- outputs ----------------
def node_to_link(n):
    t, name = n["type"], urllib.parse.quote(n["name"])
    host = f"[{n['server']}]" if ":" in str(n["server"]) and not str(n["server"]).startswith("[") else n["server"]
    if t == "vmess":
        j = {"v": "2", "ps": n["name"], "add": n["server"], "port": str(n["port"]), "id": n.get("uuid"),
             "aid": str(n.get("alter_id") or 0), "scy": n.get("cipher") or "auto",
             "net": n.get("network") or "tcp", "type": "none", "host": n.get("host") or "",
             "path": n.get("path") or n.get("grpc_service") or "",
             "tls": "tls" if n.get("tls") else "", "sni": n.get("sni") or ""}
        return "vmess://" + b64e(json.dumps(j, ensure_ascii=False))
    if t == "ss":
        ui = base64.urlsafe_b64encode(f"{n.get('cipher')}:{n.get('password')}".encode()).decode().rstrip("=")
        s = f"ss://{ui}@{host}:{n['port']}"
        if n.get("plugin"): s += "/?plugin=" + urllib.parse.quote(n["plugin"])
        return s + "#" + name
    if t == "ssr":
        main = f"{n['server']}:{n['port']}:{n.get('protocol') or 'origin'}:{n.get('cipher')}:{n.get('obfs') or 'plain'}:{b64e(n.get('password') or '').rstrip('=')}"
        qs = urllib.parse.urlencode({"remarks": b64e(n["name"]).rstrip("="),
             "protoparam": b64e(n.get("protocol_param") or "").rstrip("="),
             "obfsparam": b64e(n.get("obfs_param") or "").rstrip("=")})
        return "ssr://" + base64.urlsafe_b64encode(f"{main}/?{qs}".encode()).decode().rstrip("=")
    if t == "socks5":
        auth = ""
        if n.get("username"):
            auth = urllib.parse.quote(n["username"]) + (":" + urllib.parse.quote(n["password"]) if n.get("password") else "") + "@"
        return f"socks5://{auth}{host}:{n['port']}#{name}"
    qs = {}
    if t == "vless":
        qs["encryption"] = "none"
        qs["security"] = "reality" if n.get("reality_pbk") else ("tls" if n.get("tls") else "none")
        if n.get("flow"): qs["flow"] = n["flow"]
        if n.get("reality_pbk"): qs["pbk"] = n["reality_pbk"]
        if n.get("reality_sid"): qs["sid"] = n["reality_sid"]
        if n.get("fp"): qs["fp"] = n["fp"]
        user = n.get("uuid") or ""
    elif t == "tuic":
        user = urllib.parse.quote(n.get("uuid") or "") + ":" + urllib.parse.quote(n.get("password") or "")
        if n.get("congestion"): qs["congestion_control"] = n["congestion"]
        if n.get("alpn"): qs["alpn"] = n["alpn"]
    elif t == "hysteria2":
        user = urllib.parse.quote(n.get("password") or "")
        if n.get("obfs"): qs["obfs"] = n["obfs"]
        if n.get("obfs_password"): qs["obfs-password"] = n["obfs_password"]
        if n.get("insecure"): qs["insecure"] = "1"
    else:  # trojan
        user = urllib.parse.quote(n.get("password") or "")
    if n.get("sni"): qs["sni"] = n["sni"]
    if t in ("vless", "trojan"):
        net = n.get("network") or "tcp"
        if net != "tcp": qs["type"] = net
        if n.get("path"): qs["path"] = n["path"]
        if n.get("host"): qs["host"] = n["host"]
        if n.get("grpc_service"): qs["serviceName"] = n["grpc_service"]
        if n.get("insecure"): qs["allowInsecure"] = "1"
    scheme = "hy2" if t == "hysteria2" else t
    return f"{scheme}://{user}@{host}:{n['port']}?{urllib.parse.urlencode(qs)}#{name}"

def clash_proxy(n, relay_name=None):
    t = n["type"]; lines = [f"  - name: {q(n['name'])}", f"    type: {t}",
                            f"    server: {q(n['server'])}", f"    port: {n['port']}"]
    if n.get("uuid"): lines.append(f"    uuid: {q(n['uuid'])}")
    if n.get("password") is not None and t != "socks5": lines.append(f"    password: {q(n['password'])}")
    if t in ("ss", "ssr", "vmess") and n.get("cipher"): lines.append(f"    cipher: {q(n['cipher'])}")
    if t == "vmess": lines.append(f"    alterId: {int(n.get('alter_id') or 0)}")
    if t == "socks5":
        if n.get("username"): lines.append(f"    username: {q(n['username'])}")
        if n.get("password"): lines.append(f"    password: {q(n['password'])}")
    if t == "ssr":
        lines += [f"    protocol: {q(n.get('protocol') or 'origin')}", f"    obfs: {q(n.get('obfs') or 'plain')}"]
        if n.get("protocol_param"): lines.append(f"    protocol-param: {q(n['protocol_param'])}")
        if n.get("obfs_param"): lines.append(f"    obfs-param: {q(n['obfs_param'])}")
    if t == "ss" and n.get("plugin"):
        pname, _, popts = n["plugin"].partition(";")
        lines.append(f"    plugin: {q(pname)}")
        if popts:
            lines.append("    plugin-opts:")
            for kv in popts.split(";"):
                if "=" in kv:
                    k, v = kv.split("=", 1); lines.append(f"      {k}: {q(v)}")
    if n.get("tls") or t in ("trojan", "hysteria2", "tuic"):
        if t in ("vmess", "vless"): lines.append("    tls: true")
        if n.get("sni"): lines.append(f"    {'servername' if t in ('vmess','vless','trojan') else 'sni'}: {q(n['sni'])}")
    if n.get("insecure"): lines.append("    skip-cert-verify: true")
    if n.get("flow"): lines.append(f"    flow: {q(n['flow'])}")
    if n.get("fp"): lines.append(f"    client-fingerprint: {q(n['fp'])}")
    if n.get("reality_pbk"):
        lines += ["    reality-opts:", f"      public-key: {q(n['reality_pbk'])}"]
        if n.get("reality_sid"): lines.append(f"      short-id: {q(n['reality_sid'])}")
    net = n.get("network") or "tcp"
    if t in ("vmess", "vless", "trojan") and net != "tcp":
        lines.append(f"    network: {net}")
        if net == "ws":
            lines.append("    ws-opts:")
            if n.get("path"): lines.append(f"      path: {q(n['path'])}")
            if n.get("host"): lines += ["      headers:", f"        Host: {q(n['host'])}"]
        if net == "grpc" and n.get("grpc_service"):
            lines += ["    grpc-opts:", f"      grpc-service-name: {q(n['grpc_service'])}"]
    if t == "hysteria2" and n.get("obfs"):
        lines += [f"    obfs: {q(n['obfs'])}"]
        if n.get("obfs_password"): lines.append(f"    obfs-password: {q(n['obfs_password'])}")
    if t == "tuic" and n.get("congestion"):
        lines.append(f"    congestion-controller: {q(n['congestion'])}")
    if n.get("alpn"):
        lines.append("    alpn: [" + ", ".join(q(a) for a in str(n["alpn"]).split(",")) + "]")
    lines.append("    udp: true")
    if relay_name: lines.append(f"    dialer-proxy: {q(relay_name)}")
    return lines

def out_clash(nodes, relay=None):
    out = ["mixed-port: 7890", "allow-lan: false", "mode: rule", "log-level: info", "proxies:"]
    for n in nodes:
        out += clash_proxy(n, relay if relay and n["name"] != relay else None)
    names = [n["name"] for n in nodes]
    out += ["proxy-groups:", f"  - name: {q('🚀 节点选择')}", "    type: select",
            "    proxies: [" + ", ".join(q(x) for x in ["♻️ 自动选择"] + names) + "]",
            f"  - name: {q('♻️ 自动选择')}", "    type: url-test",
            "    url: http://www.gstatic.com/generate_204", "    interval: 300",
            "    proxies: [" + ", ".join(q(x) for x in names) + "]",
            "rules:", "  - MATCH,🚀 节点选择"]
    return "\n".join(out) + "\n"

def singbox_outbound(n, relay=None):
    t = n["type"]
    o = {"type": {"ss": "shadowsocks", "socks5": "socks"}.get(t, t), "tag": n["name"],
         "server": n["server"], "server_port": n["port"]}
    if t == "ss": o.update(method=n.get("cipher"), password=n.get("password"))
    elif t == "vmess": o.update(uuid=n.get("uuid"), security=n.get("cipher") or "auto", alter_id=int(n.get("alter_id") or 0))
    elif t == "vless":
        o["uuid"] = n.get("uuid")
        if n.get("flow"): o["flow"] = n["flow"]
    elif t == "trojan": o["password"] = n.get("password")
    elif t == "hysteria2":
        o["password"] = n.get("password")
        if n.get("obfs"): o["obfs"] = {"type": n["obfs"], "password": n.get("obfs_password") or ""}
    elif t == "tuic":
        o.update(uuid=n.get("uuid"), password=n.get("password"))
        if n.get("congestion"): o["congestion_control"] = n["congestion"]
    elif t == "socks5":
        o["version"] = "5"
        if n.get("username"): o["username"] = n["username"]
        if n.get("password"): o["password"] = n["password"]
    elif t == "ssr":
        o.update(type="shadowsocks", method=n.get("cipher"), password=n.get("password"))
    if n.get("tls") or t in ("trojan", "hysteria2", "tuic"):
        tls = {"enabled": True}
        if n.get("sni"): tls["server_name"] = n["sni"]
        if n.get("insecure"): tls["insecure"] = True
        if n.get("alpn"): tls["alpn"] = str(n["alpn"]).split(",")
        if n.get("fp"): tls["utls"] = {"enabled": True, "fingerprint": n["fp"]}
        if n.get("reality_pbk"):
            tls["reality"] = {"enabled": True, "public_key": n["reality_pbk"], "short_id": n.get("reality_sid") or ""}
        o["tls"] = tls
    net = n.get("network") or "tcp"
    if t in ("vmess", "vless", "trojan") and net in ("ws", "grpc", "http"):
        tr = {"type": net}
        if net == "ws":
            if n.get("path"): tr["path"] = n["path"]
            if n.get("host"): tr["headers"] = {"Host": n["host"]}
        if net == "grpc" and n.get("grpc_service"): tr["service_name"] = n["grpc_service"]
        o["transport"] = tr
    if relay and n["name"] != relay: o["detour"] = relay
    return {k: v for k, v in o.items() if v is not None}

def out_singbox(nodes, relay=None):
    names = [n["name"] for n in nodes]
    cfg = {"log": {"level": "info"},
           "dns": {"servers": [{"tag": "remote", "address": "https://dns.google/dns-query", "detour": "🚀 节点选择"},
                               {"tag": "local", "address": "223.5.5.5", "detour": "direct"}],
                   "final": "remote"},
           "inbounds": [{"type": "mixed", "tag": "mixed-in", "listen": "127.0.0.1", "listen_port": 7890}],
           "outbounds": [{"type": "selector", "tag": "🚀 节点选择", "outbounds": ["♻️ 自动选择"] + names, "default": "♻️ 自动选择"},
                         {"type": "urltest", "tag": "♻️ 自动选择", "outbounds": names,
                          "url": "http://www.gstatic.com/generate_204", "interval": "5m"}]
                        + [singbox_outbound(n, relay) for n in nodes]
                        + [{"type": "direct", "tag": "direct"}],
           "route": {"final": "🚀 节点选择", "auto_detect_interface": True}}
    return json.dumps(cfg, ensure_ascii=False, indent=2)

def convert(nodes, fmt, relay=None):
    if fmt == "clash": return out_clash(nodes, relay)
    if fmt == "singbox": return out_singbox(nodes, relay)
    links = "\n".join(node_to_link(n) for n in nodes)
    if fmt == "base64": return b64e(links)
    return links  # links

# ---------------- pipeline ----------------
def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "clash.meta/1.0 sub-web", "Accept": "*/*"})
    ctx = ssl.create_default_context()
    with urllib.request.urlopen(req, timeout=20, context=ctx) as r:
        data = r.read(MAX_FETCH + 1)
    if len(data) > MAX_FETCH: raise ValueError("订阅内容过大")
    return data.decode("utf-8", "ignore")

def collect(cfg):
    nodes, tgs, errors = [], [], []
    for url in cfg.get("sources") or []:
        url = url.strip()
        if not url: continue
        try: parse_content(fetch(url), nodes, tgs)
        except Exception as e: errors.append(f"{url[:60]}… 拉取失败: {e}（服务器为 IPv6-only，IPv4-only 的订阅源拉不到，可改粘贴内容）")
    if cfg.get("text"): parse_content(cfg["text"], nodes, tgs)
    # filters
    protos = cfg.get("protos") or []
    if protos: nodes = [n for n in nodes if n["type"] in protos]
    regions = cfg.get("regions") or []
    if regions: nodes = [n for n in nodes if region_of(n["name"]) in regions]
    inc = (cfg.get("include") or "").strip()
    if inc: nodes = [n for n in nodes if inc.lower() in n["name"].lower()]
    exc = (cfg.get("exclude") or "").strip()
    if exc: nodes = [n for n in nodes if exc.lower() not in n["name"].lower()]
    if cfg.get("dedupe", True):
        seen, uniq = set(), []
        for n in nodes:
            k = (n["type"], str(n["server"]).lower(), n["port"], n.get("uuid") or n.get("password") or "")
            if k not in seen: seen.add(k); uniq.append(n)
        nodes = uniq
    prefix = (cfg.get("prefix") or "").strip()
    seen_names = {}
    for n in nodes:
        if prefix: n["name"] = prefix + n["name"]
        base = n["name"]
        if base in seen_names:
            seen_names[base] += 1; n["name"] = f"{base} #{seen_names[base]}"
        else: seen_names[base] = 1
    # tg dedupe
    seen_tg, uniq_tg = set(), []
    for t in tgs:
        k = (t["server"], t["port"], t["secret"])
        if k not in seen_tg: seen_tg.add(k); uniq_tg.append(t)
    return nodes, uniq_tg, errors

def relay_of(nodes, cfg):
    kw = (cfg.get("chain") or "").strip()
    if not kw: return None
    for n in nodes:
        if kw.lower() in n["name"].lower(): return n["name"]
    return None

def sign(payload):
    return hmac.new(SECRET.encode(), payload.encode(), hashlib.sha256).hexdigest()[:20]

def make_sub_url(host, cfg, fmt):
    raw = zlib.compress(json.dumps(cfg, ensure_ascii=False).encode(), 9)
    d = base64.urlsafe_b64encode(raw).decode().rstrip("=")
    return f"http://{host}/sub?format={fmt}&d={d}&t={sign(d)}"

UI = r"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>订阅转换 · sub-web</title>
<style>
*{box-sizing:border-box}body{margin:0;font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;
background:linear-gradient(160deg,#0b1020,#131a33 60%,#1a1033);color:#e8ecf8;min-height:100vh}
.wrap{max-width:860px;margin:0 auto;padding:20px 14px 60px}
h1{font-size:26px;margin:14px 0 4px}.sub{color:#9aa7c7;font-size:13px;margin-bottom:18px}
.card{background:rgba(255,255,255,.05);border:1px solid rgba(255,255,255,.09);border-radius:16px;padding:16px;margin-bottom:14px}
label{display:block;font-size:13px;color:#b9c4e2;margin:10px 0 6px}
textarea,input,select{width:100%;background:#0d1326;border:1px solid #2a3557;border-radius:10px;color:#e8ecf8;
padding:11px 12px;font-size:14px;outline:none}textarea:focus,input:focus{border-color:#6d7cff}
textarea{min-height:96px;resize:vertical;font-family:ui-monospace,Menlo,monospace;font-size:12.5px}
.row{display:flex;gap:10px;flex-wrap:wrap}.row>*{flex:1;min-width:140px}
.chips{display:flex;flex-wrap:wrap;gap:6px}
.chip{padding:6px 12px;border-radius:999px;border:1px solid #2a3557;background:#0d1326;cursor:pointer;font-size:13px;user-select:none}
.chip.on{background:linear-gradient(90deg,#5b6cff,#9b5bff);border-color:transparent;color:#fff}
button{background:linear-gradient(90deg,#5b6cff,#9b5bff);color:#fff;border:0;border-radius:12px;
padding:13px 18px;font-size:15px;font-weight:600;cursor:pointer;width:100%}
button.ghost{background:#1a2342;width:auto;padding:9px 14px;font-size:13px}
#out{min-height:180px}.meta{font-size:13px;color:#9aa7c7;margin:8px 0;white-space:pre-wrap;word-break:break-all}
.err{color:#ffb3b3}.tg a{color:#7fd0ff;word-break:break-all}
table{width:100%;border-collapse:collapse;font-size:12.5px}td,th{padding:6px 4px;border-bottom:1px solid #232c4a;text-align:left}
.copyline{display:flex;gap:8px}.copyline input{flex:1}
</style></head><body><div class="wrap">
<h1>🔀 订阅转换</h1><div class="sub">Clash / sing-box / 通用订阅 / 节点链接 互转 · 订阅 URL 自动更新 · 本机自建</div>
<div class="card">
<label>订阅链接（每行一个，可多个合并）</label>
<textarea id="sources" placeholder="https://example.com/sub?token=..."></textarea>
<label>或粘贴节点链接 / 订阅内容（Clash YAML、sing-box JSON、base64、vmess:// vless:// 等、TG 代理链接）</label>
<textarea id="text" placeholder="vmess://...&#10;vless://..."></textarea>
<div class="row"><div><label>输出格式</label><select id="format">
<option value="clash">Clash YAML</option><option value="singbox">sing-box JSON</option>
<option value="base64">base64 通用订阅</option><option value="links">节点链接列表</option></select></div>
<div><label>名称前缀</label><input id="prefix" placeholder="如 [自建] "></div></div>
<label>协议筛选（不选=全部）</label><div class="chips" id="protos"></div>
<label>地区筛选（不选=全部）</label><div class="chips" id="regions"></div>
<div class="row"><div><label>包含关键词</label><input id="include"></div>
<div><label>排除关键词</label><input id="exclude"></div>
<div><label>链式中转（填中转节点名关键词，其余节点走它落地）</label><input id="chain" placeholder="留空=不链式"></div></div>
<label><input type="checkbox" id="dedupe" checked style="width:auto"> 节点去重</label>
<div style="height:10px"></div><button id="go">转换</button>
<div class="meta" id="meta"></div></div>
<div class="card"><label>订阅 URL（导入客户端自动更新，含签名 token）</label>
<div class="copyline"><input id="suburl" readonly placeholder="转换后生成"><button class="ghost" onclick="cp('suburl')">复制</button></div>
<label>转换结果</label><textarea id="out" readonly></textarea>
<div style="height:8px"></div><button class="ghost" onclick="cp('out')">复制结果</button>
<button class="ghost" onclick="dl()">下载文件</button>
<div class="meta tg" id="tg"></div><div id="nodes"></div></div>
</div><script>
const KEY=new URLSearchParams(location.search).get('key')||'';
const PROTOS=['vmess','vless','trojan','ss','ssr','hysteria2','tuic','socks5'];
const REGIONS=['香港','台湾','日本','新加坡','美国','韩国','英国','德国','法国','荷兰','加拿大','澳大利亚','俄罗斯','印度','土耳其','其他'];
function chips(id,items){const el=document.getElementById(id);
 items.forEach(x=>{const s=document.createElement('span');s.className='chip';s.textContent=x;
 s.onclick=()=>s.classList.toggle('on');el.appendChild(s)})}
chips('protos',PROTOS);chips('regions',REGIONS);
const picked=id=>[...document.querySelectorAll('#'+id+' .chip.on')].map(e=>e.textContent);
function cp(id){const e=document.getElementById(id);e.select();navigator.clipboard.writeText(e.value);e.blur()}
function dl(){const f=document.getElementById('format').value;
 const ext={clash:'yaml',singbox:'json',base64:'txt',links:'txt'}[f];
 const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([document.getElementById('out').value]));
 a.download='sub.'+ext;a.click()}
document.getElementById('go').onclick=async()=>{
 const meta=document.getElementById('meta');meta.textContent='转换中…';
 const cfg={sources:document.getElementById('sources').value.split('\n').map(s=>s.trim()).filter(Boolean),
  text:document.getElementById('text').value,format:document.getElementById('format').value,
  prefix:document.getElementById('prefix').value,protos:picked('protos'),regions:picked('regions'),
  include:document.getElementById('include').value,exclude:document.getElementById('exclude').value,
  chain:document.getElementById('chain').value,dedupe:document.getElementById('dedupe').checked};
 try{
  const r=await fetch('/api/convert'+(KEY?'?key='+encodeURIComponent(KEY):''),
   {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(cfg)});
  const j=await r.json();
  if(!r.ok){meta.innerHTML='<span class="err">'+(j.error||r.status)+'</span>';return}
  document.getElementById('out').value=j.output;
  document.getElementById('suburl').value=j.sub_url;
  meta.textContent='共 '+j.count+' 个节点'+(j.relay?' · 中转: '+j.relay:'')+
   (j.errors.length?'\n⚠️ '+j.errors.join('\n⚠️ '):'');
  document.getElementById('tg').innerHTML=j.tg_links.length?
   'Telegram 代理（一键打开）：<br>'+j.tg_links.map(l=>'<a href="'+l+'">'+l+'</a>').join('<br>'):'';
  document.getElementById('nodes').innerHTML=j.nodes.length?
   '<table><tr><th>名称</th><th>协议</th><th>地区</th><th>服务器</th></tr>'+
   j.nodes.map(n=>'<tr><td>'+n.name+'</td><td>'+n.type+'</td><td>'+n.region+'</td><td>'+n.server+':'+n.port+'</td></tr>').join('')+'</table>':'';
 }catch(e){meta.innerHTML='<span class="err">'+e+'</span>'}
};
</script></body></html>"""

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def send_body(self, code, body, ctype="application/json; charset=utf-8"):
        if isinstance(body, str): body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Profile-Update-Interval", "12")
        self.end_headers(); self.wfile.write(body)
    def authed(self, qs):
        return not KEY or qs.get("key", [""])[0] == KEY or self.headers.get("X-Key") == KEY
    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(u.query)
        if u.path == "/":
            if not self.authed(qs):
                return self.send_body(401, "需要访问密钥：在网址后加 ?key=你的密钥（安装时打印，存于 /etc/sub-web.env）", "text/plain; charset=utf-8")
            return self.send_body(200, UI, "text/html; charset=utf-8")
        if u.path == "/health":
            return self.send_body(200, "ok", "text/plain")
        if u.path == "/sub":
            d = qs.get("d", [""])[0]; t = qs.get("t", [""])[0]
            if not d or not hmac.compare_digest(sign(d), t):
                return self.send_body(403, json.dumps({"error": "token 无效"}))
            try:
                cfg = json.loads(zlib.decompress(b64d(d)).decode())
            except Exception:
                return self.send_body(400, json.dumps({"error": "参数损坏"}))
            fmt = qs.get("format", [cfg.get("format", "clash")])[0]
            nodes, tgs, errors = collect(cfg)
            if not nodes:
                return self.send_body(502, json.dumps({"error": "无可用节点", "errors": errors}, ensure_ascii=False))
            ctype = {"clash": "text/yaml; charset=utf-8", "singbox": "application/json; charset=utf-8"}.get(fmt, "text/plain; charset=utf-8")
            return self.send_body(200, convert(nodes, fmt, relay_of(nodes, cfg)), ctype)
        return self.send_body(404, json.dumps({"error": "not found"}))
    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(u.query)
        if u.path != "/api/convert":
            return self.send_body(404, json.dumps({"error": "not found"}))
        if not self.authed(qs):
            return self.send_body(401, json.dumps({"error": "密钥错误"}, ensure_ascii=False))
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            return self.send_body(413, json.dumps({"error": "内容过大"}, ensure_ascii=False))
        try:
            cfg = json.loads(self.rfile.read(length).decode() or "{}")
        except Exception:
            return self.send_body(400, json.dumps({"error": "JSON 解析失败"}, ensure_ascii=False))
        fmt = cfg.get("format", "clash")
        nodes, tgs, errors = collect(cfg)
        if not nodes and not tgs:
            return self.send_body(422, json.dumps({"error": "没有解析到节点", "errors": errors}, ensure_ascii=False))
        relay = relay_of(nodes, cfg)
        host = self.headers.get("Host", "localhost")
        sub_cfg = {k: cfg.get(k) for k in ("sources", "text", "prefix", "protos", "regions", "include", "exclude", "chain", "dedupe")}
        result = {"count": len(nodes), "relay": relay, "errors": errors,
                  "output": convert(nodes, fmt, relay) if nodes else "",
                  "sub_url": make_sub_url(host, sub_cfg, fmt),
                  "tg_links": [t["link"] for t in tgs],
                  "nodes": [{"name": n["name"], "type": n["type"], "region": region_of(n["name"]),
                             "server": n["server"], "port": n["port"]} for n in nodes]}
        return self.send_body(200, json.dumps(result, ensure_ascii=False))

if __name__ == "__main__":
    import socket
    class Server(ThreadingHTTPServer):
        address_family = socket.AF_INET6
        daemon_threads = True
        def server_bind(self):
            try: self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
            except Exception: pass
            super().server_bind()
    try:
        srv = Server(("::", PORT), Handler)
    except OSError:
        srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"sub-web listening on port {PORT}", flush=True)
    srv.serve_forever()
