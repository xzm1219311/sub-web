# sub-web 网页版订阅转换

单文件 Python（标准库零依赖）订阅转换工具，深色中文界面，手机适配。为 512MB / IPv6-only 小 VPS 设计。

## 一键安装（Debian/Ubuntu，root）

```bash
curl -fsSL https://cdn.jsdelivr.net/gh/xzm1219311/sub-web@main/install.sh | bash
```

> 用 jsDelivr 是因为 `raw.githubusercontent.com` 没有 IPv6，IPv6-only 机器拉不到。脚本幂等，重复运行即更新。

装完打印带访问密钥的网址 `http://[<IPv6>]/?key=...`，密钥存 `/etc/sub-web.env`。systemd 服务 `sub-web`，80 端口双栈，开机自启、崩溃重启、内存上限 300M。

## 功能

- 输入：多个订阅链接合并 / 粘贴内容；自动识别 Clash YAML、sing-box JSON、base64 通用订阅、单节点链接
- 协议：vmess / vless（含 Reality）/ trojan / ss / ssr / hysteria2 / tuic / socks5
- Telegram 代理链接（t.me/proxy、tg://proxy）单独保留为一键打开链接；socks 链接转成节点
- 输出：Clash YAML（带节点选择/自动测速组）、sing-box JSON、base64 通用、节点链接列表
- 生成带签名 token 的订阅 URL，导入客户端自动更新（服务端每次拉取时现转换）
- 节点去重、协议/地区筛选、包含/排除关键词、名称前缀
- 链式代理：填中转节点名关键词，其余节点自动加 `dialer-proxy`（Clash）/ `detour`（sing-box）走中转落地

## 注意

- 服务器 IPv6-only 时，拉取只有 IPv4 的订阅源会失败（页面会报错提示），改粘贴订阅内容即可；生成的订阅 URL 客户端拉取、节点直连均不受影响（客户端需能访问服务器 IPv6）。
- 订阅 URL 里含源订阅信息（压缩+签名防篡改，但非加密），不要公开分享。
