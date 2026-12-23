# 免费 AI 额度巡检台

版本：v1.0.0（2026-12-22 正式首发）

面向普通人的免费 AI 额度到期与扣费风险巡检工具。一句话：**双击打开一个网页，每天看一眼，就知道该去哪领、有没有可能扣费，能查到余额的渠道还能显示真实剩余。**

**三种用法，按需选：**

- **电脑版（普通人够用）**：双击打开，每天看一眼。电脑一关机服务就停，手机端打不开、定时微信推送也发不出。
- **NAS 版（家里有 NAS）**：常开在 NAS 上，电脑关机也不影响，手机能看、微信推送照常发。
- **闲置小主机 / 旧电脑常开版（体验完整）**：没有 NAS 但有闲置小主机或旧电脑，长期开着当「小服务器」，效果和 NAS 版一样完整，功耗还低（斐讯 N1 / 电视盒子也能跑，见下面两节）。

**手机扫码只是附带功能，微信推送才是手机主力**：人在外面打不开家里局域网，靠每天定时推送看摘要；扫码只在家里 WiFi 下方便临时看一眼。

![巡检台首页截图](assets/screenshot.svg)

真实界面截图：浏览器打开巡检台首页的样子，移动优先卡片布局，字够大、按钮够大，支持深浅色。

---

# 上层：普通人版

## 它能做什么

- **提醒**：今天该去哪领取免费额度。
- **记账**：在网页上点「标记已领」记住今天领没领（跨日自动重置）。
- **一键直达**：点大按钮直接打开官方页面领取或看控制台。
- **真实余额**：点「同步余额」，有官方接口的渠道会显示接口实测剩余额度和同步时间。
- **风险分级**：按超额政策标出低 / 中 / 高 / 未知扣费风险。
- **手机同步**：在家里同一 WiFi 下用手机扫码打开同一个巡检台，标记、同步、直达都能点，和电脑状态一致。
- **微信推送**：绑 Server 酱后，人在外面打不开家里 WiFi 的巡检台，也能在微信收到每天的摘要。

**绑 key、绑微信推送都是可选的**：不绑也能正常用「提醒 + 标记 + 一键直达」，页面和下面都会明说每一项绑定了有什么用、不绑有什么影响。

领取动作始终由你本人在官方页面完成，工具不替你登录、不替你签到。

## 下载与启动（解压即用）

Windows 正式发布的是**便携 zip**（下载文件名 `free-quota-watch-v1.0.0-windows.zip`）：下载后解压到一个文件夹，双击里面的 **`启动巡检台.exe`** 就能打开，浏览器会自动弹出巡检台页面。

- **免安装**：不用装 Python、不用 `pip` 装任何东西、不用注册账号、不填账号密码。
- **删文件夹即卸载**：配置、状态文件（`config.local.json`、`state.json`）和 exe 都在同一个文件夹里，不往系统目录、注册表写东西；不想用了把整个文件夹删掉即可。
- **exe 是谁打的**：发布时由 GitHub 的 Windows 机器用 PyInstaller 按 `quota_watch.spec` 自动打包产出（见 `.github/workflows/build-windows.yml`），不是在你电脑上装的。

> 不需要 exe 的话也可以下载**源码版**（需要自己装 Python 3，见下）；便携 zip 里的 exe 双击即用，不用装 Python。

### 首次打开 Windows 可能弹「安全提示」怎么点

exe 没有代码签名，Windows 第一次运行可能弹出蓝色提示「Windows 已保护你的电脑」。这是正常现象，按下面点一次即可，之后不会再弹：

1. 别点「关闭」，点提示框里的「**更多信息**」。
2. 展开后点「**仍要运行**」。
3. 浏览器随后打开巡检台页面即可正常使用。

如果你从公司/公共网络下载，先确认文件来源可信再运行。

### 源码版 / Mac / Linux 怎么启动

源码版需要 **Python 3.7 或更高版本**（不用 `pip` 装任何依赖）：

1. 到 python.org 下载安装 Python 3，安装时勾选「**Add Python to PATH**」。
2. 把所有文件放进**同一个文件夹**，保持 `启动巡检台.bat`、`quota_watch.py`、`config.example.json` 在一起，不要改文件名。
3. Windows 双击 **`启动巡检台.bat`**；Mac / Linux 用 `启动巡检台.command`（首次需在终端执行一次 `chmod +x 启动巡检台.command`），或在文件夹里打开终端运行 `python3 quota_watch.py serve`。

如果双击后提示「没找到 Python 3」，回去确认第 1 步的「Add Python to PATH」已勾选，装好后重新双击。双击后黑窗口一闪而过是正常现象（服务在后台继续运行），怎么退出见下一节。

### 双击后黑窗口一闪而过 / 怎么退出（重要）

- **黑窗口一闪就关 = 启动成功，不是失败**：`启动巡检台.bat` 会优先找一个「无窗口」的 Python（`pyw` / `pythonw`）在后台启动服务，`start` 之后这个黑色命令行窗口**立刻自动关闭**，所以你看到的是「闪一下就没了」。浏览器随后会自动打开巡检台页面——**服务仍在后台运行，窗口关掉 ≠ 服务停了，不用再双击第二次**。
- **怎么退出（停止服务）**：在巡检台页面点「**退出巡检台**」按钮，确认后服务停止。这个按钮**只在本机桌面页面出现**：手机端（局域网访问）没有，NAS / 常开版也没有。
- **没有 `pyw` / `pythonw` 时**：脚本会回退到普通 `python` 启动，这时**会保留黑色命令行窗口**，窗口里会写明「未检测到无窗口 Python，改用普通方式启动。这种方式会保留一个黑色命令行窗口，请保持窗口开启」。这种回退模式下，既可以关掉窗口 / 按 `Ctrl+C` 停止，也可以在页面点「退出巡检台」按钮，两种方式都有效。
- **NAS / 常开模式不受影响**：NAS 版（Docker、`serve --nas`）和闲置小主机常开版（`NAS模式-开机自启.bat` / `quota-watch.service`）本来就是常开设计，**没有「退出巡检台」按钮**，也**不能通过退出接口停止**（接口返回 403）。要停就在 NAS 上停容器，或在任务管理器结束进程；电脑版怎么折腾都不影响它们。

## 开机自动启动（可选，默认关）

电脑版可以在配置页打开「**开机自动启动**」开关；这是**可选功能，默认关闭**。不开就跟以前一样——每次用都得双击 `启动巡检台.bat`。

- **开启后**：每次开机登录 Windows，巡检台都会**自动在后台启动**，不用再双击；把巡检台页面**加入浏览器收藏夹**，以后点收藏夹随时能进（前提是电脑已开机、服务在跑）。服务只在后台运行，不弹窗打扰你。
- **关闭后**：不会再自动启动，**每次都要双击** `启动巡检台.bat` 才能打开。
- **谁能改**：**只有 Windows 桌面的本机**能改这个开关（在配置页操作）。手机端连配置页都进不去、改不了；NAS / 常开版页面没有这个开关。Mac / Linux 等非 Windows 系统打开配置页只会看到「当前系统不支持开机自动启动，仅 Windows 桌面版可用」，按钮置灰，不会报错。便携 exe 版目录里没有 `启动巡检台.bat`，开启时会如实提示找不到启动脚本，请用源码版或系统自启。
- **状态怎么看**：配置页会显示当前「已开启 / 未开启」，完全以启动文件夹里有没有本程序那一个快捷方式为准；不写注册表、不往系统里塞东西。关闭时只删本程序那一个快捷方式，不动启动文件夹里别人的东西。

## 新手引导（首次打开的三步）

第一次在电脑上打开页面，会有一个可跳过的「三步上手」引导，看完或点「跳过引导」后就不再打扰（这个状态记在本机 `state.json`，手机端不会弹）：

1. **先看看，不绑也能用**——提醒、签到直达现在就能用；今天领过了就点卡片下的「标记已领」，明天自动回到「未领」。
2. **绑 key，看真实余额（可选）**——想看真实剩余额度，点「配置密钥」；每把钥匙都写了去哪拿、绑了有什么用、不绑会怎样。
3. **绑微信推送，人在外面也能收到（可选）**——在配置页填 Server 酱 SendKey，每天到点把摘要推到微信。不绑也能正常用电脑和手机。

## 页面怎么用

打开后就是今天的巡检台，不用敲任何命令：

- **标记已领**：每张渠道卡片下方有一个大按钮。领完点一下变成「已领 ✓」；点错了再点一次可以取消。记录只保存在本机 `state.json` 的日期里，明天自动回到「未领」。
- **同步余额**：点页面顶部的「同步余额」。工具会去查有官方接口的渠道，成功后页面自动刷新显示真实剩余。没有配置密钥的渠道会明确标「未配置密钥」并降级为「仅直达」，**不会假装同步成功，也不会编数字**。
- **刷新**：点「刷新」重新读取本机状态（例如跨天后想立刻看到已领状态重置）。
- **签到直达 / 控制台**：点卡片上的大按钮，在浏览器新标签页打开官方页面，由你本人领取或查看。
- **数据来源**：每张卡片会标「接口实测同步 / 规则推算 / 仅直达」之一；同步失败会写明原因并降级显示。

## 手机同步（同一 WiFi 扫码）

电脑页面点「**手机访问**」，会展开一个面板显示二维码、链接和一串 **8 位临时验证码**（避开 I/O/0/1 等易混字符）；用手机相机扫码打开即可。

- 手机端首次访问需要带正确的验证码（链接自带 `code` 参数会自动通过），之后手机会自动记住。
- 电脑有多个网卡时，面板会出现一个下拉框列出探测到的局域网 IP（按 192.168 → 10 → 172.16 排序，自动滤掉虚拟网卡、回环、链路本地等无效地址）；选中后二维码和链接会立刻更新，请确保手机和所选网卡在同一个 WiFi。只有一个网卡时不显示这个下拉框。
- 扫码后标记已领、同步余额、直达链接在手机上都能点，和电脑是同一份状态。
- **只限家里同一个 WiFi**：这个服务默认只在电脑上，手动点开「手机访问」才临时开放给局域网；**人在外面打不开**，也不做公网映射。每天在外面看摘要靠下面的微信推送。
- 关掉「手机访问」开关或停止服务后，验证码立即作废，手机上的访问也失效。
- 手机上**不能改密钥、不能增删渠道、不能改推送设置**：配置相关操作只允许在电脑本机进行，手机端连配置入口都不显示。
- 如果面板提示「未能自动探测电脑 IP」，按提示在电脑上查看本机局域网 IP 后手动输入地址；工具不会编一个假地址给你。

> 老版本用「手机报告」下载 `report.html` 再传到手机的方式已被手机真同步取代。

## 装在 NAS 上（常开版，电脑关机也能用）

上面的电脑版有个硬限制：**电脑一关机，服务就停了**——手机端打不开，定时微信推送也发不出去。家里有 NAS（飞牛 fnOS、群晖等都行）的话，把巡检台常开在 NAS 上，这两个问题就都没了。

大白话步骤（飞牛 fnOS / 群晖通用）：

1. 把本项目整个文件夹拷到 NAS 的共享目录（比如 `/volume1/docker/quota-watch`）。
2. 在 NAS 的 Docker / Container Manager（飞牛叫 Docker，群晖叫 Container Manager）里新增「项目 / Compose」，目录选刚拷贝的文件夹，让它读取 `docker-compose.yml` 启动。
3. 普通用户**只改一行**：compose 里 `ports` 左边的 `8766`，想换端口就改这个数字；右边的 `8766` 别动。其余不用改，保存并启动容器。
4. 打开这个容器的「日志」，找到一行 `[NAS] 首次启动，一次性初始化码：XXXXXXXXXXXX`（12 位）。这个码**只本次启动有效、用完即失效**。
5. 手机或电脑连家里 WiFi，浏览器打开 `http://NAS的IP:8766/`，页面要求填上面的初始化码并设置一个**管理员口令**（至少 6 位）。设完就进巡检台；以后再打开都要输这个口令。
6. 进「配置密钥」绑 key、绑微信推送；点页面「手机扫码」会显示 NAS 局域网地址的二维码和链接（**不含任何口令或密钥**），手机扫一扫、输入管理员口令就能用，标记 / 同步 / 直达都和电脑上一样。

安全边界（务必看清）：

- **只给家里局域网用**。千万不要在路由器上做端口映射把 `8766` 暴露到公网，也不要从外网访问；巡检台没为公网设计，暴露出去等于把管理页面挂在网上。
- **管理员口令别用弱口令**，也别和 NAS、路由器用同一个。口令只以加盐哈希存在 NAS 的 `./data/admin.json`，不存明文、不回显；忘了只能重置（配置和状态也一起清掉），所以记牢。
- 连续输错口令会临时锁定；初始化码在重启且没设置完时会重新生成，旧码作废。
- 只接受局域网 IP / 本机名访问，公网域名 Host 一律拒绝；表单提交还要同源校验，防跨站和 DNS 重绑定。
- 手机扫码是**附带功能**，微信推送才是手机端主力：人在外面打不开家里局域网，靠每天定时推送看摘要。

## 用闲置小主机 / 旧电脑常开（没有 NAS 也能常开）

没有 NAS 也没关系：找一台闲置的小主机、旧笔记本或旧电脑长期开着，就能达到和 NAS 版一样完整的效果（电脑关机也不影响、手机能看、定时微信推送照发）。原理就是让那台机器开机后自动跑巡检台的 NAS 模式——局域网访问 + 管理员口令鉴权，和 NAS 版是同一套，只是机器换成闲置设备。

Windows（那台闲置电脑装 Windows）：

1. 把发布包整个文件夹拷到那台电脑，比如 `D:\quota-watch`。
2. 给里面的 **`NAS模式-开机自启.bat`** 建快捷方式放进「启动」文件夹：右键这个文件选「创建快捷方式」，按 `Win+R` 输入 `shell:startup` 回车，把**快捷方式**（不要复制 bat 本体，它要留在项目文件夹里找程序）放进打开的文件夹。以后每次开机登录 Windows，巡检台都会**最小化自动运行**，不弹窗打扰你。
3. 首次启动：一次性初始化码会写进 `D:\quota-watch\data\nas.log`。浏览器打开 `http://那台电脑的局域网IP:8766/`，填初始化码并设置一个**管理员口令**（至少 6 位）。以后再打开都要输这个口令。
4. 让那台电脑保持开机、别关机（也别设自动睡眠），手机和微信推送就一直能用。

Linux（那台闲置电脑装 Ubuntu / Debian 等）：

1. 把文件夹放到 `/opt/quota-watch`。
2. 建一个专用用户并授权（更安全，避免用 root 跑）：`sudo useradd -r -s /usr/sbin/nologin qwatch` 然后 `sudo chown -R qwatch:qwatch /opt/quota-watch`。
3. 把发布包里的 **`quota-watch.service`** 拷到 `/etc/systemd/system/`，按文件里的注释改好 `WorkingDirectory` 和 `ExecStart` 两处占位路径（改成你的实际路径）。
4. 运行 `sudo systemctl daemon-reload` 再 `sudo systemctl enable --now quota-watch`。
5. 用 `journalctl -u quota-watch -f` 看一次性初始化码，浏览器打开 `http://那台机器的局域网IP:8766/` 设置管理员口令。

功耗与常开大白话：

- 旧笔记本 / 迷你主机通常 **5~20 瓦**，按 10 瓦算，24 小时常开一个月约 7 度电，也就几块钱；比买台新 NAS 省事，旧机器利用起来就行。
- 注意关掉系统的「自动睡眠 / 休眠」，不然机器睡了服务就断。系统更新可能重启，重启后服务会自启，初始化码只在第一次设置时需要。
- 安全和 NAS 版完全一致：**只限家里局域网**，管理员口令别用弱口令，**不要在路由器做端口映射把 `8766` 暴露到公网**。

## 斐讯 N1 / 电视盒子跑 Armbian（ARM 小盒子常开）

斐讯 N1、各类电视盒子刷了 Armbian（或其他 ARM Linux）后，也能常开巡检台。这类盒子功耗极低（通常 **2~5 瓦**），24 小时开着很合适，适合当家里常驻的小服务器。

巡检台是**零依赖 Python 标准库**，ARM 架构直接能跑，不用 `pip` 装任何东西。两种路线二选一：

- **直接 Python + systemd（推荐普通人，少一层）**：
  1. 盒子刷好 Armbian、能 SSH 登录，确认有 Python 3（`python3 --version`；多数 Armbian 自带）。
  2. 把项目文件夹拷到盒子，比如 `/opt/quota-watch`。
  3. 用上面那个 `quota-watch.service`，把 `WorkingDirectory` / `ExecStart` 改成盒子上的实际路径，拷到 `/etc/systemd/system/`，再 `systemctl daemon-reload && systemctl enable --now quota-watch`。
  4. `journalctl -u quota-watch -f` 看初始化码，浏览器打开 `http://盒子的局域网IP:8766/` 设置管理员口令。
- **Docker（可选，需用 ARM64 镜像）**：镜像要按 ARM64 构建（用 buildx 多架构，或在盒子上本地 `docker build`）；盒子上本地构建慢又占空间，所以**普通人推荐上面的直接 Python + systemd**，少一层。

安全口径和 NAS 版一致：**只限家里局域网**，复用 NAS 模式的管理员口令鉴权，**不做公网端口映射**。

## 微信推送（人在外面也能收到）

想在外面也能看到每天的巡检摘要，用 Server 酱把消息推到微信（免费版每天 5 条）。开通三步：

1. 到 **sct.ftqq.com** 用微信扫码登录。
2. 关注「**方糖服务号**」。
3. 复制页面上的 **SendKey**，粘贴到巡检台「配置密钥」页的「微信推送（Server 酱）」区，保存。

配置页还有：

- **测试推送**：发一条测试消息，页面如实显示成功 / 失败原因（不会回显 SendKey）。
- **推送到微信**：手动推一次当前摘要。
- **每日定时推送**：勾「开启定时推送」并填时间（如 `09:00`），服务开着时到点自动推一次，当天只推一次；默认关。

推送内容**只有**：日期、今日已领 / 未领计数、每个渠道的已领 / 未领状态和直达链接。**绝不含密钥、SendKey、余额明细数字**；SendKey 只保存在本机 `config.local.json`，页面只显示尾号，输入框不预填，留空表示不修改，可点「清除 SendKey」删掉。

> 不绑推送完全不影响电脑和手机上的正常使用，只是人在外面时收不到微信摘要。

## 渠道：预设只是示例，可以自己加

配置页里的预设渠道只是**常用示例**，不是全部。想盯的渠道不在列表里，就在配置页「渠道管理」里自己加一个：填名称、直达链接（只认 `http://` 或 `https://`，可留空）、重置规则、备注即可；没有官方余额接口的渠道也能加，照样能提醒 + 直达。不想要的可以删掉，删错了点「**恢复默认预设**」能把预设找回来。

渠道清单只保存在本机 `config.local.json`，不进仓库；手机端不能增删渠道。规则以各官方页面为准。

当前预设渠道（全部为常用示例，规则以官方为准）：魔搭 ModelScope、Cloudflare Workers AI、商汤 SenseNova、Gemini 免费层、Groq 免费层、WorkBuddy / CodeBuddy 签到积分、AtomCode CodingPlan、七牛云 Conatus 免费 Token、AMD Token Factory。其中**七牛云 Conatus 免费 Token 为限时活动，活动至 2026-12-31 截止，到期后是否延续以七牛云官方页面为准**；**只有魔搭和 Cloudflare 有官方余额接口**，配好密钥后点「同步余额」能读到真实剩余；其余渠道标「仅直达 / 规则推算」，不显示编造的数字。

## 配置页每把钥匙去哪拿

只有想看真实余额时才需要填。点「配置密钥」进入，每把钥匙都写了「去哪拿 / 绑了有什么用 / 不绑有什么影响」。输入框**留空表示不修改**；已配置的密钥只显示「已配置（尾号 xxxx）」，页面**不回显完整密钥**；点「保存配置」写入本机 `config.local.json`（已被 `.gitignore` 忽略，不会进仓库、上传或写进报告）。

| 渠道 / 字段 | 去哪拿 | 绑了有什么用 | 不绑的影响 |
| --- | --- | --- | --- |
| 魔搭 ModelScope — 访问令牌 `token` | 在魔搭控制台的 API 令牌 / 密钥页面创建 | 点「同步余额」能读到魔粒真实剩余，不用自己去控制台数 | 提醒和签到直达照常，只是该渠道显示「仅直达」，不显示真实数字 |
| Cloudflare Workers AI — 账户 ID `account_id` | Cloudflare 控制台账户页面查看（不是密码） | 配合只读分析令牌，同步今天用了多少 Neurons、还剩多少 | 提醒和控制台直达照常，不显示真实余额 |
| Cloudflare Workers AI — 只读分析令牌 `token` | Cloudflare 控制台 API 令牌 / 密钥页面创建，只需授予读取分析 / Workers AI 权限 | 同上 | 同上 |
| New API（自建网关）— 站点地址 `base` | 你自己搭建的 New API 站点完整地址，须以 `http://` 或 `https://` 开头 | 把你自建网关的渠道余额同步进来集中看 | 不填地址这个渠道就不出现在巡检列表，提醒和直达不受影响 |
| New API（自建网关）— 管理员令牌 `admin_token` | 该平台控制台 API 令牌 / 密钥页面创建，需有查看渠道权限 | 同上 | 同上 |
| New API（自建网关）— 用户 ID `new_api_user` | New API 面板里的用户 ID，作为请求头 `New-Api-User` 的值 | 同上 | 同上 |
| OpenAI 兼容中转 — 中转站地址 `base` | 你使用的 OpenAI 兼容中转站完整地址，须以 `http://` 或 `https://` 开头 | 把中转站的美元额度同步进来集中看 | 不填就不加入巡检列表，提醒和直达不受影响 |
| OpenAI 兼容中转 — API 令牌 `token` | 该平台控制台 API 令牌 / 密钥页面创建 | 同上 | 同上 |
| Server 酱 — SendKey | sct.ftqq.com 微信扫码登录 → 关注方糖服务号 → 复制 SendKey | 把每天摘要推到微信，人在外面也能收到 | 电脑 / 手机照常用，只是外面收不到微信摘要 |

不知道令牌在哪拿，就按字段说明去该平台控制台的 API 令牌 / 密钥页面创建；本工具不会编造网址，也不会向任何你没填过的地址发请求。

## 数据来源怎么看

报告 / 页面里每个渠道都会标三种来源之一：

- **接口实测同步**：真的从官方接口取到了余额，附同步时间和真实剩余。
- **规则推算**：来自你的手动标记，或公开免费层规则推算（如 Groq）。
- **仅直达**：没有可用接口，只给你官方链接（如商汤、Gemini）。

同步失败时，会写明「同步失败：原因」并把该渠道降级显示，**绝不假装同步成功，也不编数字**。

## 红线声明

- 不存账号密码、不存 API 密钥到仓库（密钥只在本地 `config.local.json`）。
- 不模拟登录、不读浏览器登录态、不绕验证码、不自动签到。
- 请求只发往用户自己填写的地址；官方接口地址来自公开文档；同步请求遇到重定向直接失败，不跟随。
- 不编 URL 和数字；额度和规则以各官方页面为准，可能变动，请自行核对。
- 本地服务默认只绑 127.0.0.1；手机访问需主动开启且带临时验证码；配置、推送、渠道增删只允许本机操作；推送内容脱敏。

## 常见问题

**Q：不绑 key / 不绑推送，这工具还能用吗？**
A：能。提醒、标记已领、一键直达、手机同步（同一 WiFi）都不用绑；绑 key 只是多看真实余额，绑推送只是人在外面也能收到摘要。

**Q：为什么不直接帮我签到？**
A：自动签到通常意味着保存账号密码、模拟登录、识别并绕过验证码，这些正是红线，也容易违反平台规则导致账号受限。领取这一步留给你本人，最安全可控。

**Q：不联网能用吗？**
A：能。生成报告完全不联网；只有点「同步余额」或发微信推送才会向外部发请求。

**Q：我的密钥安全吗？**
A：密钥只放本地 `config.local.json`（已被 `.gitignore` 忽略，不会被提交）。页面只显示尾号，`state.json` 只存日期和同步结果，不存任何令牌；服务不记请求日志。手机端看不到配置页，也改不了密钥。

**Q：为什么商汤、Gemini、Groq 没有真实余额？**
A：按调研结论：商汤官方没有公开余额查询 API；Gemini 官方明确无公开接口读剩余配额；Groq 没有独立余额端点，响应头虽能看剩余但需发请求才产生、会消耗额度，所以我们不主动探测。详见文档下半部分的说明。

**Q：支持哪些渠道？**
A：预设魔搭 ModelScope、Cloudflare Workers AI、商汤 SenseNova、Gemini 免费层、Groq 免费层、WorkBuddy / CodeBuddy 签到积分、AtomCode、七牛云 Conatus、AMD Token Factory；配置页还能填 New API / OpenAI 兼容中转这类需要自填地址的渠道，也能自己加任意渠道。

---

# 下层：专业版（命令行与架构）

普通用户不需要看这一层。使用 `python3 quota_watch.py <命令>` 调用；默认不带命令时执行 `report`。

## 命令一览

| 命令 | 作用 |
| --- | --- |
| `report` | 生成 `report.md` / `report.html`（不联网，默认命令） |
| `sync` | 拉取真实余额并重新生成报告（需 `config.local.json`） |
| `mark "魔搭 ModelScope"` / `mark --all` | 手动标记今日已领（写明日期，只记日期字符串） |
| `serve` | 启动本地浏览器版巡检台，默认只绑 127.0.0.1 |
| `serve --nas` | NAS 常开版：固定绑 0.0.0.0:8766，管理员口令鉴权（Docker 默认） |

`serve` 可加 `--port 8765`（首选端口，被占用则向后顺延；NAS 模式忽略此项，固定 8766）、`--no-browser`（不自动打开浏览器）、`--config` / `--local-config` / `--state`（指定文件路径）。NAS 模式另有 `--nas` / `--data-dir`（也可用环境变量 `QUOTA_WATCH_NAS=1` / `QUOTA_WATCH_DATA_DIR`）。`report` / `sync` / `mark` 的行为与旧版完全一致。

## 本地服务架构与安全模型

`serve` 用 Python 标准库 `http.server.ThreadingHTTPServer` 实现，零第三方依赖，代码在 `quota_watch.py`。安全模型如下（与代码一致）：

- **默认只绑 127.0.0.1**：`create_server()` 固定绑回环地址，外部主机连不上；首选端口被占用时向后顺延最多 50 个。启动后 `webbrowser.open()` 自动打开本机页面。只有用户主动点页面「手机访问」，运行期状态 `RuntimeState.enable_lan()` 才把监听重绑到 `0.0.0.0`（尽量同端口）；关掉开关或停服务即回到 `127.0.0.1`（`disable_lan()`）。
- **临时验证码**：开启手机访问时 `_new_access_code()` 用 `secrets.choice()` 生成 8 位随机验证码，字符集 `ABCDEFGHJKLMNPQRSTUVWXYZ23456789` 避开 I/O/0/1 等易混字符，页面显示二维码 + 带 `code` 参数的链接。手机首次访问必须带正确 `code` 或 HttpOnly Cookie（`qw_access`，`SameSite=Lax`），错误 / 缺失返回 403；验证通过后写 cookie，后续自动通过。关闭开关时 `access_code` 清空，旧验证码与旧 cookie 立即失效。电脑本机访问永远不需要验证码。
- **多网卡候选 IP**：`candidate_lan_ips()` 用 `_enum_local_ipv4()` 枚举本机所有 IPv4，按 `_lan_ip_priority()` 过滤（排除 127/8、169.254/16、198.18/15 虚拟网卡段、组播与保留段）并排序（192.168 > 10 > 172.16）；开启手机访问时默认选最像家庭 WiFi 的那个。`RuntimeState.select_lan_ip()` 只接受候选列表内的 IP，页面下拉切换走 `POST /api/lan/select`，非法 IP 返回 400，只改运行期状态、不落盘。
- **手机端禁改密钥 / 禁增删渠道 / 禁改推送**：配置查看 / 保存 / 清除、渠道增 / 删 / 恢复默认、推送配置 / 测试 / 立即推送、局域网开关、新手引导完成标记等端点一律走 `_local_only()`，非本机 Host 直接 403；页面对手机端也不渲染配置 / 推送入口。手机端只保留标记、同步、刷新与直达。
- **Host / Origin 校验（防跨站与 DNS 重绑定）**：本机模式维持严格校验——所有 POST 必须带本机 `Origin` / `Referer`，`Host` 必须是本机名；局域网模式在允许列表里追加本机局域网 IP，但仍要求局域网请求的 Origin 主机与 Host 一致且同源，拒绝跨站 POST；`Host` 必须是本机名或本机局域网 IP，否则 403。没有任何来源头的请求一律拒绝。
- **推送脱敏**：`build_push_content()` 只含日期、已领 / 未领计数、每渠道状态与 `http/https` 直达链接；绝不含密钥 / SendKey / 余额明细数字。失败文案经 `_scrub()` 处理，绝不回显 SendKey。`send_serverchan()` 走 `_NoRedirectHandler`，不跟随重定向、带 10 秒超时、错误如实降级。
- **同步不跟随重定向**：`_NoRedirectHandler` 保留，同步请求遇到 3xx 直接失败不跟随（避免 Authorization 头被带到别域）；直达链接只认 `http/https`。
- **密钥不回显、不落日志**：配置视图只给「已配置（尾号 xxxx）」；输入框永远不预填；handler 的 `log_message()` 被关闭，任何请求参数都不写日志；错误文案经 `_scrub()` 脱敏后才写状态 / 返回页面。
- **同步仍走现有适配器**：`web_sync()` 复用 `fetch_balance()`，不另造请求逻辑；无密钥返回「未配置」并降级，不假装成功。`config.local.json` 之外的密钥不会被写入任何报告或页面。

主要接口：

- `GET /` 巡检台首页、`GET /config` 配置页（本机限定）、`GET /api/state` 状态视图。
- `POST /api/mark`（标记 / 取消）、`POST /api/sync`（同步）、`POST /api/config`（保存配置）、`POST /api/config/clear`（清除）。
- `POST /api/channels/add` / `delete` / `restore`（渠道增删与恢复默认）、`POST /api/onboarding/done`（引导完成）。
- `POST /api/lan/enable` / `disable` / `GET /api/lan/status` / `POST /api/lan/select`（手机访问开关、状态与候选 IP 切换，本机限定）。
- `POST /api/push/config` / `test` / `now`（推送配置、测试推送、立即推送，本机限定）。
- 另有定时推送线程 `_push_scheduler()`：每 20 秒检查一次，`should_push_now()` 按配置时间判断，当天只推一次（成功与否都记当天已尝试）。

数据流：

```
config.example.json（公开规则 + 适配器类型，进仓库）
        +
config.local.json（密钥 / SendKey / 渠道清单，仅本地、gitignore）← 不进仓库、不回显
        │
        ├── report 命令 ──→ 只读 state.json 的标记 ──→ report.md / report.html（不联网）
        ├── sync 命令 ──→ 合并配置 + 密钥 ──→ fetch_balance(适配器) ──→ state.json + 报告
        └── serve 命令 ──→ 默认 127.0.0.1 本地服务（主动开才重绑 0.0.0.0 + 验证码）
                              │
                              ├── --nas：固定 0.0.0.0:8766 + 管理员口令鉴权（数据落 /data）
                              │            ├── 未登录：只返回登录页
                              │            └── 登录后：标记 / 同步 / 配置 / 推送 / 扫码
                              ├── 本机：配置 / 推送 / 渠道增删 / 手机访问开关
                              ├── 手机（验证码）：标记 / 同步 / 直达（同 state）
                              ├── POST /api/sync ──→ fetch_balance ──→ state.json（脱敏）
                              └── 定时推送线程 ──→ Server 酱（脱敏，不跟随重定向）
```

`state.json` 的两段：`claimed`（手动标记的日期，跨日自动失效）和 `sync`（最近一次同步结果）；另有 `onboarding_done` 标记新手引导是否已完成。`sync` 每次整体替换 `sync` 段，避免显示过期成功记录。

## NAS 模式架构与鉴权（与代码一致）

`serve --nas`（或环境变量 `QUOTA_WATCH_NAS=1`）进入 NAS 模式；Docker 镜像默认就是 NAS 模式。与桌面模式的区别：

- **固定监听**：`create_server(..., strict=True)` 只绑 `0.0.0.0:8766`，端口被占用直接报错退出（不顺延），保证和 compose 端口映射对得上；不调用 `webbrowser.open()`。定时推送线程照常启动。
- **数据目录**：`--data-dir` / `QUOTA_WATCH_DATA_DIR` 指定，Docker 默认 `/data`。`config.local.json`、`state.json`、`admin.json` 都落这里，容器重建不丢；桌面模式路径行为完全不变。
- **一次性初始化码**：`AdminAuth` 发现没有 `admin.json` 时用 `secrets` 生成 12 位初始化码打到 stdout（容器日志），不落盘、不回显。`POST /api/nas/init` 校验该码后用 `hashlib.pbkdf2_hmac('sha256', ...)` 加 16 字节随机盐、200000 轮写入 `admin.json`，只存盐和哈希、绝不存明文。初始化成功即置空初始化码；未初始化就重启会生成新码，旧码失效。
- **会话 cookie**：`POST /api/nas/login` 校验口令后发 `qw_admin` 随机 token（`secrets.token_urlsafe(32)`），属性 `HttpOnly; SameSite=Lax; Max-Age=86400`，服务端内存记过期时间，24 小时过期；退出登录或重启即失效。未登录访问任何页面 / API 只得到登录页；配置 / 改密钥 / 推送 / 渠道增删等 POST 返回 401。
- **限速**：每次登录失败固定延迟 0.25 秒，连续 5 次失败锁定 30 秒（初始化同样受限），挡局域网暴力猜口令。
- **Host / 同源**：`_nas_host_ok()` 只放行回环、RFC1918 私有 IPv4、本机主机名与 `.local` mDNS 名，公网域名一律 403（防 DNS 重绑定）；`_nas_csrf_ok()` 要求 POST 带 `Origin` / `Referer` 且主机名与 `Host` 完全一致，没有来源头一律拒绝，不回退到「本机就放行」。
- **手机扫码**：`GET /api/nas/info` 返回由请求 `Host` 推导的 `http://<NAS局域网IP>:8766/` 及二维码（可用 `QUOTA_WATCH_LAN_URL` 显式覆盖），链接里没有任何码或口令；手机打开仍是登录页，登录后标记 / 同步 / 直达全能用。
- **健康检查**：Dockerfile 的 HEALTHCHECK 只做 TCP 端口探测，不访问任何页面，不绕过鉴权。

闲置小主机 / 旧电脑 / 斐讯 N1 等 ARM 盒子常开时，直接复用这套 NAS 模式，只是把容器换成 `quota-watch.service`（systemd 自启、非 root 用户）或 Windows 自启脚本（`NAS模式-开机自启.bat`，最小化运行），鉴权与数据目录逻辑完全相同；N1 等 ARM 设备推荐直接 Python 运行，不走 Docker 镜像。

## 架构说明（适配器）

零依赖 Python 标准库实现，单文件 CLI（源码 `quota_watch.py`）。核心是一组渠道适配器，通过统一接口 `fetch_balance(channel_config)` 返回结构化结果 `BalanceResult`：

| 字段 | 含义 |
| --- | --- |
| `ok` | 是否成功拿到真实数据 |
| `remaining` / `used` | 剩余 / 已用额度（数字或 `None`） |
| `unit` | 单位 |
| `source` | 适配器标识 |
| `synced_at` | 同步时间（ISO8601，成功时填写） |
| `error` | 错误信息（失败时填写） |
| `detail` | 补充描述 |

四类适配器（实现均在 `quota_watch.py`）：

| 适配器 | 请求 | 解析 | 失败处理 |
| --- | --- | --- | --- |
| New API | `GET {base}/api/channel/`，头 `Authorization: Bearer <管理员令牌>` + `New-Api-User` | 防御式解析余额 / 已用字段（多候选字段名），可用 `channel_id` / `channel_name` 定位渠道 | 解析不到报同步失败，不编数字 |
| OpenAI 兼容余额 | `GET {base}/v1/dashboard/billing/subscription` 取 `hard_limit_usd`；`GET {base}/v1/dashboard/billing/usage` 取 `total_usage`（分） | `余额 = hard_limit_usd - total_usage/100` | 缺字段报同步失败 |
| Cloudflare Workers AI | `POST https://api.cloudflare.com/client/v4/graphql`，`aiInferenceAdaptiveGroups` 查今日（UTC）`sum.totalNeurons` | `剩余 = 10000 - 已用` | GraphQL 错误 / 结构异常报同步失败 |
| 魔搭 ModelScope | `GET https://www.modelscope.cn/openapi/v1/magicubes/balance`，头 `Authorization: Bearer <令牌>` | 取 `data.available_balance` | 缺字段报同步失败 |

所有请求带超时（默认 10 秒）与异常处理；HTTP 错误、非法 JSON、字段缺失一律转成 `ok=False` 的结构化结果，由报告层降级显示。

## 配置字段表

渠道级字段（`channels` 数组每一项）：

| 字段 | 说明 |
| --- | --- |
| `name` | 渠道显示名，也是本地密钥的关联键 |
| `adapter` | 适配器类型：`newapi` / `openai` / `cloudflare` / `modelscope`；留空表示不联网 |
| `source` | 未同步时的数据来源：`api`（有适配器）/ `estimate`（规则推算）/ `direct`（仅直达） |
| `quota` / `reset_rule` / `expiry` | 额度说明 / 重置规则 / 到期说明（公开信息，以官方为准） |
| `overage_policy` | 超额政策，决定风险等级 |
| `claim_url` / `console_url` | 官方公开链接，不确定留空 |
| `notes` | 规则来源备注（预设渠道，注明以官方页面为准） |

本地密钥字段（`config.local.json` 的 `channels` 下按渠道名填写）：

| 适配器 | 必填字段 | 可选字段 |
| --- | --- | --- |
| `newapi` | `base`、`admin_token`、`new_api_user` | `channel_id`、`channel_name`、`unit` |
| `openai` | `base` | `token` |
| `cloudflare` | `account_id`、`token` | — |
| `modelscope` | `token` | `unit` |

页面配置页把这四个适配器做成四个配置槽位；自建 / 中转渠道保存后会写入 `config.local.json` 的 `_web_extra_channels`，由 `serve` 加入巡检列表（不改变 CLI `sync` 的行为）。用户自加 / 删除渠道同样只改本机 `config.local.json`：删除预设渠道记入隐藏列表，`恢复默认预设` 会把它们找回来且不动用户自己加的渠道。`config.example.json` 的 `_适配器配置示例` 与 `_config_local_示例` 两个段落演示了四类适配器的完整字段，均用占位符。

## 数据来源三级与边界

| 来源 | 含义 | 何时出现 |
| --- | --- | --- |
| 接口实测同步 | 官方接口实测，附同步时间与真实剩余 | `sync` 同步成功 |
| 规则推算 | 手动标记或公开规则推算 | 手动标记过、或渠道 `source=estimate` |
| 仅直达 | 无可用接口，只给官方链接 | 渠道 `source=direct`，或同步失败后的降级 |

同步失败不会显示成「接口实测同步」，而是降级并写明错误原因。各渠道默认来源及其原因（依据内部调研结论）：

- **魔搭 ModelScope、Cloudflare Workers AI**：有官方接口，默认 `api`，配置密钥后同步可实测。
- **商汤 SenseNova**：官方文档只说余额在账户页查看，未找到公开余额查询 API → `仅直达`。
- **Gemini 免费层**：官方明确无公开 API / OAuth / 响应头读剩余配额，只能看 AI Studio 页面 → `仅直达`。
- **Groq 免费层**：无独立余额端点；响应头能看剩余但需发请求才产生、会消耗免费额度，工具不主动探测 → `规则推算 + 直达`。
- **WorkBuddy / CodeBuddy、AtomCode、七牛云 Conatus、AMD Token Factory**：无公开余额接口，按官方公开规则整理 → `仅直达 / 规则推算`，额度数字以官方页面为准，不写死。

## 便携版打包（Windows）

- 发布包由 `.github/workflows/build-windows.yml` 在 `windows-latest` 上用 PyInstaller（`quota_watch.spec`）打出单文件 `启动巡检台.exe`（无控制台窗口，双击默认启动本地服务并打开浏览器），下载文件名 `free-quota-watch-v1.0.0-windows.zip`；exe 与 `config.example.json` / `README.md` / `LICENSE` 放进同一个 zip。其中 `state.json` 被 `.gitignore` 忽略、仓库检出里没有，不能从仓库复制（会让构建失败），由工作流在打包时生成一个空的 `state.json`（`{"claimed": {}}`）一起放进 zip。程序按当前目录读写 `config.local.json` 与 `state.json`，所以 exe 和源码版的数据文件同目录。
- 启动 bat 保持 **CRLF + UTF-8** 并在首行后 `chcp 65001`（LF 版 Windows 报错；Win10/11 可用）。
- 工作流在推送 main 后自动打包，并幂等创建 v1.0.0 标签与 Release，把 `free-quota-watch-v1.0.0-windows.zip` 作为 Release 附件供下载（Release 已存在则不重复创建）。

## 测试覆盖

`tests/test_quota_watch.py`，用 `unittest.mock` 模拟 `urllib`，不碰真实密钥与账号。当前 **164 项测试**（全部通过），覆盖：

- 四类适配器解析（含防御式字段名、定位渠道、余额计算公式、查询体含账号与 UTC 日期）。
- 同步失败降级：HTTP 错误、GraphQL 错误、字段缺失、占位符令牌 → `ok=False` 且不编数字，报告不显示「接口实测同步」。
- 数据来源标注：三级来源、手动标记、同步成功 / 失败 / 未配置的标注。
- 状态跨日、风险分级、报告渲染、HTML 转义与移动优先。
- `sync` 子命令：无密钥仍生成报告并提示未配置、密钥不泄漏到状态与报告。
- 本地服务：标记 / 取消、同步无密钥降级、配置不回显完整密钥、清除配置、错误脱敏、服务只绑 127.0.0.1、端口占用顺延、跨站 POST 被拒。
- 退出接口权限：本机 POST `/api/exit` 成功并置停止标志（看门狗据此 shutdown 真正停服务）、手机 / 局域网请求 403、桌面本机页面有退出按钮而手机端没有、NAS 模式页面无退出按钮且退出接口 403。
- 手机访问：默认关闭、开启后验证码校验通过与拒绝、关闭后失效、手机端禁访问配置 / 推送 / 渠道端点；候选 IP 过滤（排除 198.18/19、169.254、127 等）与排序（192.168 > 10 > 172.16）、8 位验证码避开易混字符、`/api/lan/select` 切换后链接变化且非法 IP 被拒。
- 渠道管理：自加渠道链接校验（非法链接拒绝）、删除预设、恢复默认、增删持久化、手机端禁增删。
- 新手引导只在本机首次显示且可跳过。
- 推送：内容脱敏（无密钥 / SendKey / 余额数字）、测试推送无 SendKey 与接口失败降级、定时推送到点只推一次、不跟随重定向。
- 二维码：零依赖生成结构（尺寸 / 定位图案）与链接编码。
- NAS 部署文件：Dockerfile / docker-compose.yml / .dockerignore 关键字段校验。
- 自启文件：Windows 自启 bat（UTF-8+CRLF、`--nas`、最小化）与 systemd 单元（WorkingDirectory / ExecStart / Restart=always / 非 root 用户）；README 三档定位、斐讯 N1 / Armbian 文案存在性。

运行：

```sh
python3 -m unittest discover -s tests
```

全过后可重新生成报告验证：

```sh
python3 quota_watch.py report
```

## 路线图

- 接入更多有官方余额接口的渠道。
- 报告增加历史趋势（本地存储，仍不上传）。
- 增加渠道分组与自定义风险策略。
- 可选的定时同步（由用户自己的设备调度）。

## 贡献指南

欢迎提 issue 与 PR。新增渠道适配器时：实现 `fetch_balance` 的一个分支，返回 `BalanceResult`，并在 `tests/` 中补 mock 测试。不要提交任何真实密钥、账号或私人地址；示例配置只能用占位符。

## 许可证

MIT，见 [LICENSE](LICENSE)。

## 版本记录

- **v1.0.0（2026-12-22）正式首发**：零依赖（仅 Python 标准库）；真实余额同步与三级数据来源标注、一键直达与领取提醒；Server 酱微信推送（脱敏定时摘要）；同一 WiFi 手机扫码真同步；电脑版 / NAS 常开版 / 闲置小主机常开版三档部署；严守安全红线（不存账号密码 / 不模拟登录 / 不读浏览器登录态 / 不绕验证码 / 不自动签到 / 请求只发往用户自填地址 / 不编 URL 与数字，领取动作由本人在官方页面完成）。

### 开发迭代记录（v3.x 及更早，内部迭代版本号，非正式发布版本）

- **v3.4.0（2026-12-20）**：无窗口启动（pyw/pythonw，黑窗口一闪即关）+ 页面「退出巡检台」按钮（仅本机）+ 配置页「开机自动启动」可选开关（默认关，Windows 启动文件夹快捷方式）；合计 158 项测试。
- **v3.3.0（2026-12-20）**：常开部署补齐——新增 Windows 开机自启脚本（`NAS模式-开机自启.bat`，最小化运行 NAS 模式、GBK+CRLF）与 Linux systemd 单元示例（`quota-watch.service`，非 root 用户、Restart=always）；README 新增闲置小主机 / 旧电脑常开、斐讯 N1 / 电视盒子 Armbian 两节，定位改三档（电脑版 / NAS 版 / 闲置小主机常开版），手机扫码附带、微信推送主力；新增自启文件与文案测试，合计 149 项。
- **v3.2.0（2026-12-20）**：NAS 常开版——`serve --nas` / `QUOTA_WATCH_NAS=1` 固定 0.0.0.0:8766、管理员口令鉴权（一次性初始化码 + pbkdf2 加盐哈希 + 会话 cookie + 失败限速）、局域网 Host / 同源校验、数据目录持久化；新增 Dockerfile / docker-compose.yml / .dockerignore；桌面模式行为不变。
- **v3.1.0（2026-12-20）**：手机扫码真同步（同一 WiFi + 临时验证码，手机禁改密钥 / 禁增删渠道）、Server 酱微信推送（开通三步 / 免费每天 5 条 / 推送脱敏 / 不跟随重定向）、新手引导三步、自加 / 删除 / 恢复默认渠道、便携 zip 打包配置（exe 由 GitHub Windows 机器发布时打包）；专业层同步安全模型。
- **v3.0.0（2026-12-20）**：从命令行版改为普通人版；新增双击启动器（`启动巡检台.bat` / `启动巡检台.command`）、`serve` 子命令、127.0.0.1 本地服务、浏览器页面（标记 / 同步 / 刷新 / 配置）、CSRF 防护与密钥不回显；CLI `report` / `sync` / `mark` 行为不变。
- **v2.0.0（2026-12-20）**：真实同步成为核心；新增四类渠道适配器、`sync` 子命令、本地密钥隔离、数据来源三级标注；测试迁至 `tests/`。
- **v1.0.0（2026-12-20，开发迭代内部里程碑）**：一键直达版，公开规则 + 手动标记 + 移动端报告；正式首发版本号统一为上方 v1.0.0（2026-12-22）。

## English

Free-AI-Quota Inspector: monitors expiration and billing risk of free AI credits for everyday users. The Windows release is a portable zip (`free-quota-watch-v1.0.0-windows.zip`) — unzip and double-click `启动巡检台.exe`, no Python install, delete the folder to uninstall (the exe is packaged by a GitHub Windows runner at release; the source build needs Python 3). Double-click the launcher to start a local-only web page; no passwords stored, no captcha bypassing. One click opens the official sign-in page; syncs real balances where official APIs exist.

Binding keys and binding WeChat push are both optional — reminders, marks and direct links work without them. First-open beginner guide explains three steps. On the same home WiFi you can scan a QR to open the same dashboard on your phone; outside the house, Server 酱 push (free, 5 messages/day) delivers a desensitized daily summary. Preset channels are just examples — add/delete/restore your own. Each key's source, purpose and no-bind impact are explained on the config page.

Report shows one of three data sources per channel: live API sync (with sync time and real remaining), rule-based estimate (including your manual marks), or direct link only. Secrets stay in a git-ignored local `config.local.json`, never echoed to the page or logs. The local server binds only 127.0.0.1 by default; LAN access requires an explicit toggle plus a temporary access code, and the phone cannot change keys or channels; push content is desensitized and sync requests never follow redirects. Claiming is always done by you on the official page — the tool never logs in for you.
