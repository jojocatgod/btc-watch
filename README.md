# btc-watch

比特币盯盘系统，全部跑在 GitHub 上：

- **每 5 分钟**：`collect` 抓公开市场数据、扫描新区块、检测异常，写摘要和网页数据；碰到硬门槛立刻开 Issue（GitHub 会寄 email）。
- **每小时 :33**：`analyze` 让 Claude（Sonnet）读摘要并上网查新闻，写一张结构化卡片；需要行动时改用 Opus 复核；东京时间 08:33 由 Opus 写每日简报。
- **🔴 提醒发出后**：`verify` 让 Opus 立刻核实，把结论回复在同一个 Issue 下。
- **看盘网页**：https://jojocatgod.github.io/btc-watch/

这个 repo 是公开的，只放公开市场数据；持仓和计划放在私密仓库 btc-watch-plan，运行时才读取，备用是 `PLAN_CONTEXT` 密钥；任何输出写进 repo / Issue 之前都会检查是否混入个人信息。

---

## 整体流程

```
cron-job.org ──每 5 分钟──▶ collect.yml ──▶ collector.py ─┬─▶ data/web.json · candles_1h.json · digest.txt
                                              │            ├─▶ chainscan.py（新区块 → 远古币花费）
                                              │            └─▶ 🔴 开 Issue ──▶ dispatch verify.yml（Opus 核实，回复同一 Issue）
cron-job.org ──每小时 :33──▶ analyze.yml ──▶ run_analyze.sh ──▶ claude -p ──▶ post_report.py
                                                                             ├─▶ data/reports/日期.md
                                                                             ├─▶ data/feed.json（网页消息流）
                                                                             └─▶ 行动报告 / 每日简报 → 开 Issue
GitHub Pages（web/）◀── 浏览器直接读 raw.githubusercontent.com 上的 data/*.json（约 5 分钟缓存）
```

## 文件

| 文件 | 作用 |
|---|---|
| `collector.py` | 抓数据、算指标、检测事件、写摘要和网页数据、开 🔴 Issue、触发核实（只用 Python 标准库） |
| `timing.py` | 单次采集的时间上限与各来源耗时：单个来源默认最多 30 秒，全部来源合计 160 秒；超时的来源跳过、沿用上次数据，其余照常保存。链上查询（mempool.space）6 秒没回应就改用 blockstream.info，本次运行之后都先问备用。慢的运行记在 `state.json` 的 `slow_runs`，日志有 `[time]` 一行 |
| `whaletrack.py` | 大户 30 天战绩统计和纸面跟单账户（模拟，不动真钱） |
| `chainscan.py` | 远古币扫描：逐块解析，识别 P2PK 花费；用 Patoshi 特征区分「疑似中本聪」和其他早期矿工 |
| `config.json` | 支撑区、提醒价位、门槛和冷却时间、新闻源与人物、大户发现参数、美国政府地址、令牌到期日 |
| `prompts/analyze.md` | 每小时分析的指令（含 card.json 格式）；`<!--DAILY-->` / `<!--NOTDAILY-->` 块按模式取舍 |
| `prompts/verify.md` | 🔴 提醒核实指令 |
| `scripts/run_analyze.sh` · `post_report.py` | 组装指令、调用 Claude、校验卡片、写报告和 feed、开 Issue、处理复核结果 |
| `scripts/run_verify.sh` · `post_verify.py` | 核实流程：回复 Issue、打「已排除」标签、写 `data/verified.json` |
| `scripts/commit_push.sh` | verify / analyze / backtest 共用的提交推送：rebase 时自动暂存无关改动，推不上去就让工作流报错 |
| `scripts/usage.py` | 把每次调用的 token 用量追加到 `data/runs/usage.jsonl` |
| `scripts/preview_alert.py` | 生成示例邮件，供 `test-email` 工作流预览格式 |
| `web/` | 看盘网页（index.html / app.js / style.css，资源带 `?v=N` 防缓存；图表库 Lightweight Charts 4.2.0 放在 `vendor/`，随网页一起部署，不依赖外部 CDN） |
| `data/digest.txt` | 给 AI 读的精简摘要 |
| `data/web.json` | 网页读的实时数据（价格、区间、资金流、事件、大户、政府持仓、新闻、USDT 历史等） |
| `data/feed.json` | AI 卡片（每小时追加），以及 AI 整理的各类新闻、趋势判断、信号 |
| `data/candles_1h.json` | 1 小时 K 线备份（Coinbase 读不到时网页用它） |
| `data/whales.json` | 大户统计和纸面账户，网页「大户跟单」页签读取 |
| `data/chain.json` | 扫描进度和 30 天内的远古币花费记录 |
| `data/verified.json` | 核实结论（按 txid 和 `#Issue号` 记），网页和扫描统计都会用 |
| `data/context.md` | AI 的事件背景和日历，每日简报后由 Opus 更新 |
| `data/state.json` · `latest.json` | 7 天历史样本、事件、冷却记录；最新原始数值 |
| `data/reports/` · `data/runs/` | 每天的报告；运行日志和 token 用量 |
| `tests/test_chainscan.py` | 区块解析和分类的单元测试 |

## 工作流

| 工作流 | 触发 | 做什么 |
|---|---|---|
| `collect.yml` | cron-job.org 每 5 分钟（GitHub 自带 `*/5` 排程当备份） | 运行 collector，提交 `data/` |
| `analyze.yml` | cron-job.org 每小时 :33（只手动 / 外部触发） | AI 分析，提交报告、feed、verified |
| `verify.yml` | collector 开 🔴 Issue 后自动触发 | Opus 核实，回复 Issue |
| `pages.yml` | `web/` 有改动时 | 部署网页（失败会自动重试一次） |
| `test-email.yml` | 手动 | 发示例邮件（report / alert-price / alert-satoshi） |

## 数据来源（免费公开接口）

| 数据 | 来源 |
|---|---|
| 价格、K 线 | Coinbase Exchange（网页用 WebSocket 实时推送，断线时改用 REST） |
| 资金费率、未平仓、DVOL | Deribit、Hyperliquid |
| 恐惧贪婪 | alternative.me；CoinMarketCap（无密钥接口在 GitHub 上常被限流，缓存 30 分钟；可选密钥 `CMC_API_KEY`） |
| USDT 价格、市值、7 天走势 | DefiLlama、Kraken、CoinGecko |
| Coinbase 溢价（近似） | Coinbase BTC-USD 对比 Kraken BTC-USDT |
| 区块原始数据、地址余额 | mempool.space（备用 blockstream.info） |
| 大户仓位 | Hyperliquid 资金榜 + 每个地址的 clearinghouseState |
| 新闻、公开言论 | CoinDesk、Cointelegraph、Decrypt、The Block、Bitcoin Magazine 的 RSS；中文翻译用 MyMemory（每次最多 15 条） |

律动 BlockBeats 旧接口已停用，新接口需要 `BLOCKBEATS_API_KEY`，目前未接入。

## 监控内容

### 价格与市场

- 价格相对 A / B / C 三个支撑区的位置和距离，`alert_levels` 里每个价位的跌破 / 站回。
- 5 分钟、1 小时急跌急涨；30 日低点。
- 资金费率、未平仓变化、DVOL（只在上升时提醒）、恐惧贪婪、Coinbase 溢价。

### USDT

价格、流通量 24h / 7d 变化、7 天走势；相关新闻由 RSS 按关键词筛选，AI 补充判断。

### 远古币 / 中本聪

- `chainscan.py` 逐块解析，解锁脚本只有一个签名、没有见证数据的输入判定为 **P2PK 花费**。
- 来源是 2009–2010 年（≤ 54,316 块）挖矿奖励且 nonce 末字节落在 Patoshi 范围（0–9 或 19–58）→ 🔴「疑似中本聪」。这个特征有约 20% 的误报（其他矿工的块也可能落在范围内），所以每次都交给 Opus 核实。
- 单笔 ≥ 1,000 BTC 的早期 P2PK → 🔴；其他 ≤ 250,000 块的 P2PK → 🟡。
- 核实为「排除」的交易不计入 30 天中本聪统计。

### 大户（Hyperliquid）

- 不固定地址：每小时扫描资金榜前 150 名，取 BTC 仓位最大的 20 个，标为「资金榜第 N 名」。网页显示前 5 个的详情，其余 15 个可以展开。
- 资金榜上的名字是用户自己填的昵称，不代表真实身份。
- 开仓、平仓、反手、仓位变化超过 ±25% 记 🟡 事件，交给每小时 AI 判断。

### 美国政府持仓

`config.json` 里 5 个已知没收地址（Bitfinex、Silk Road、James Zhong、Bitfinex 黑客、陈志案），合计约 17.45 万 BTC。流出 ≥ 1 BTC → 🔴；流入 ≥ 100 BTC → 🟡。

### 新闻与言论

RSS 按主题（USDT / 密码学 / 远古币 / 人物言论）分类，存 7 天、最多 150 条，带中文翻译。AI 每小时再整理、补充，并给出各主题的级别。

### 宏观关键节点

`config.json` 的 `calendar` 是公开宏观日程（FOMC、CPI、非农、日银，日本时间），日期取自美联储、BLS、日本银行官网。只放日期和名称，不放任何个人金额。

- 网页：价格框下方的小标签显示下一个节点和倒计时（24 小时内变黄，1 小时内变红），点开是完整日程。
- 提醒栏：节点前约 24 小时、约 1 小时各出现一条 🟡（蓝点），不发邮件。
- AI：摘要里多一行 `MACRO`（接下来 3 个节点），24 小时内有节点时报告会提示波动和插针。
- 维护：过期条目可以删，新条目照同样格式加（`t` 写 `2027-03-18T03:00+09:00` 这种带时区的时间）。

## 提醒规则（邮件和网页一致）

**🔴 立刻开 Issue（发邮件），网页同时响铃 / 弹通知，并自动触发 Opus 核实：**
- 跌破限价：38,500、35,000、30,000
- 5 分钟跌超过 2%，或 1 小时跌超过 4%；跌破 30 日低点
- USDT 低于 $0.995，或 24 小时市值减少超过 1.2%
- 疑似中本聪的币被花费，或单笔 ≥ 1,000 BTC 的早期 P2PK
- 美国政府地址流出 ≥ 1 BTC

**🟡 只在网页「近 24 小时提醒」显示**，由下一次 :33 的 AI 合并判断（重要时 AI 会发行动报告）：
- 其他价位的跌破 / 站回、急涨
- Deribit 未平仓 1 小时减少超过 8%；DVOL 24 小时上升超过 15
- 其他早期 P2PK 花费；大户仓位变化；美国政府地址大额流入

**⚪** 只是记录（例如每日简报已发送）。

**AI 邮件**：行动报告（最多一小时一封）和每日简报（08:33）。

**邮件格式**：🔴 邮件开头写「发生了什么 / 要做什么」、当前市场表格、网页链接，原始摘要折叠在最后。

**核实**：`verify` 用 Opus 判断「排除 / 待定 / 属实」，附证据和是否需要操作，回复在同一个 Issue 下；排除的会加「已排除」标签。同类提醒 20 分钟内最多核实一次；48 小时内没有结论的 🔴 由 collector 补派，每条最多派 3 次。「待定」的会在之后每小时分析里重新核实，结论变化会再回复一次。「待定」满 7 天且收款地址的币没有再转出时，由 `chainscan.py` 自动改为「结案」（表示没有后续动静，不代表已确认是谁转的）；币若再次转出则保留「待定」继续复查。

同一类提醒有冷却时间，不会连续轰炸。

## AI 分析（analyze，每小时 :33）

- **模式**：平常 Sonnet；判断需要行动时 Opus 复核；东京时间 08:33 每日简报直接用 Opus，并更新 `data/context.md`。
- **没变化就跳过**（`scripts/skip_check.py`）：每小时那次如果距上次 AI 分析没有新的 🟡/🔴 事件、价格变动小于 1.5%、没有新新闻和言论、也没有「待定」的核实，就不调用 AI，只在网页消息流顶部写一行「未调用 AI」；最多连续跳过 3 小时。每日简报和手动触发不受影响。
- **省 token**：摘要、最新报告（截 2,500 字）、前 5 张卡片和过去 24 小时已报道过的新闻直接附在指令里，AI 不必读文件，也不会重复报旧新闻。每小时一次的指令约 2.7 万字。用量记录在 `data/runs/usage.jsonl`。
- **趋势判断**：AI 给出当前是单边下跌 / 单边上涨 / 区间盘整，网页对应显示「止跌 / 止涨 / 突破」6 个信号。买入决定只看止跌信号。
- **card.json**：级别（低 / 中 / 高）和「为什么是这个级别」、4 个格子（操作、价格位置、资金流、下一节点）、6 个信号、USDT / 远古币 / 资金流 / 言论 / 密码学的新闻和级别、需要重新核实的条目。`post_report.py` 会校验格式并检查是否混入个人信息，不合格就不写入。
- 执行失败会开 `error` Issue（6 小时内最多一次），日志在 `data/runs/last_analyze.log`。

## 看盘网页

地址：https://jojocatgod.github.io/btc-watch/ （极光风格：深色毛玻璃卡片，背景是 6 个大小随机的柔光泡泡——起始位置左上紫、右下青绿、右上玫红、左下蓝、中间淡紫，外加一个小的黄色光点；它们像水里的泡泡一样一直慢慢漂动，碰到页面边缘或彼此碰撞都会弹开（弹性碰撞，大的推得动小的；没有重力）。鼠标不吸引它们，只会「拨动」：鼠标从附近划过时，泡泡会顺着鼠标移动的方向被推一下。中本聪疑似异动时极光变红。）

**顶栏**：四个页签（各带状态点和状态文字）、整体状态、数据更新时间（超过 20 分钟未更新变黄）、声音开关、设置。中本聪疑似异动时顶栏下方出现红色横幅（已知晓 / 查看详情）。

**看盘**（宽屏三栏；1360 以下两栏；900 以下单栏）
- 左：实时价格（Coinbase WebSocket，两位小数；按设置的基准红绿显示，默认 UTC 日开）、1h / 24h / 7d、30 日低点、到 A/B/C 区还差多少、状态胶囊；下面是 K 线（Lightweight Charts，区间色带、限价线、30 日低点、成交量，可开关）。
- 中：最新 AI 判断（时间、级别、为什么是这个级别、4 格结论；新判断带 NEW 和高亮），下面是更早的判断（含「未调用 AI」的跳过记录）；再下面是近 24 小时提醒（核实结果、交易链接）。两个列表的条数随窗口高度自动调整；点任意一条或「全部消息 / 全部提醒」会打开浮层，列出全部内容（打开时从最上面开始，Esc 关闭）。
- 右：8 张卡片叠放轮播，顺序固定为：公开言论、密码学、交易信号（按趋势显示止跌 / 止涨 / 突破信号）、USDT、政府持仓、资金流、大户、远古钱包。默认每 20 秒切换（设置里可改 10 / 20 / 30 秒或关闭）；内容有更新的卡片会插队到最前并发紫光，显示满一轮或点过即变回普通。每张卡片顶边有自己的颜色。大户、言论、密码学卡片的条数随卡片高度调整，大户卡底部可直接跳到「大户跟单」。

**USDT 危机**：状态横幅、5 个指标、7 天走势（悬停看数值，0.999 / 0.995 线）、相关消息。

**中本聪 / 远古钱包**：扫描器状态、远古钱包统计和 24 小时区块柱状图、中本聪地址网格；右侧固定显示远古钱包动向（只有链上花费记录和 AI 整理的相关新闻，不放一般媒体报道）。

**大户跟单**：左边是 20 个大户的统计表（可按类型筛选）和大户动作 / 模拟成交记录；右边固定显示 6 个汇总数字、纸面账户净值、模拟规则和「什么时候才考虑真跟」的门槛。规则见下方「大户跟单（模拟）」。

**设置**（只存在本浏览器）

| 分组 | 选项 |
|---|---|
| 提醒 | 声音、浏览器通知、🟡 事件也响铃（默认只有 🔴、行动报告、每日简报响铃，和邮件一致） |
| 看盘 | 价格红绿基准（UTC 日开 / 东京 0 点 / 24 小时前）、卡片轮播间隔、新消息高亮色、自动刷新 |
| 图表 | 默认周期、图层开关（和图表右上角同步） |
| 外观 | 背景景深：光晕漂动速度和鼠标拨动的力度（关 = 静止 / 低 / 中 / 高；触屏和系统「减少动态效果」时自动关闭） |
| 其他 | 恢复默认设置；预留：自定义提醒线、静音时段 |

网页直接读 `data/*.json`，每分钟检查一次新数据；只有改 `web/` 才会重新部署。页面不显示任何持仓信息。

设计原型在 Claude 的设计画布里（极光版 · 完整原型），改版先在原型上确认，再改正式网页。

## 定时触发与看门狗

GitHub 自带的定时任务在这个仓库上大约每 6 小时才触发一次，所以改由 **cron-job.org** 触发：

- `btc-watch collect`：每 5 分钟，POST `https://api.github.com/repos/jojocatgod/btc-watch/actions/workflows/collect.yml/dispatches`，body `{"ref":"main"}`
- `btc-watch analyze`：每小时第 33 分（Asia/Tokyo），POST `…/analyze.yml/dispatches`，body `{"ref":"main","inputs":{"mode":"auto"}}`
- 请求头：`Authorization: Bearer <细粒度令牌，只限本仓库、Actions 读写>`、`Accept: application/vnd.github+json`、`X-GitHub-Api-Version: 2022-11-28`、`Content-Type: application/json`
- 令牌 2027-12-06 到期；到期前 30 天起，collector 每周开 Issue 提醒一次（日期写在 `config.json` 的 `trigger_token_expires`）。

**看门狗**：两次 collect 相隔超过 30 分钟，collector 会开 Issue 提醒。

## 密钥（Settings → Secrets and variables → Actions）

| 名称 | 必需 | 内容 |
|---|---|---|
| `CLAUDE_CODE_OAUTH_TOKEN` | 是 | 本机执行 `claude setup-token` 得到的令牌（约一年有效） |
| `PLAN_FEED_TOKEN` | 建议 | 只读私密仓库 `btc-watch-plan` 的 fine-grained 令牌。设了之后 analyze / verify 每次运行用 `scripts/plan_feed.sh` 通过 HTTPS 读取 `plan.txt`，只在内存里用（日志打码、不写进 repo） |
| `PLAN_CONTEXT` | 备用 | 读不到 btc-watch-plan 时使用的持仓与计划说明 |
| `CMC_API_KEY` | 否 | CoinMarketCap 免费密钥，避免恐惧贪婪指数被限流 |
| `BLOCKBEATS_API_KEY` | 否 | 律动新闻（尚未接入） |

## 邮件通知

1. repo 页面右上角 **Watch → All Activity**（或至少勾 Issues）。
2. GitHub **Settings → Notifications**，确认 **Watching** 勾了 **Email**。

## 手动操作

- 手动跑一次：**Actions → collect / analyze → Run workflow**。
- 预览邮件格式：**Actions → test-email → Run workflow**，选类型。
- 改门槛、价位、新闻源：编辑 `config.json`，下一次 collect 生效。

## 大户跟单（模拟，不动真钱）

由 `whaletrack.py` 实现，collector 每次运行时调用，结果写到 `data/whales.json`，网页第 4 个页签「大户跟单」显示。不发邮件，也不进 AI 摘要。

**① 大户统计**（每次 collect 更新 2 个大户，约 50 分钟轮完 20 个）
- 读取每个地址过去 30 天的公开成交记录（Hyperliquid `userFillsByTime`），只看 BTC。
- 30 分钟内的连续成交算同一个决定（TWAP、分批止盈不会被重复计数）；仓位变小的那一次算一次平仓结果，用来算胜率和盈亏比；仓位从 0 打开到回到 0（或反手）算一笔完整交易，用来算平均持仓时间。已实现盈亏扣手续费。
- 成交太多（通常是同时交易很多币种）、30 天读不完的账户，改用最近 2,000 笔成交，统计期相应缩短，网页会标出天数。
- 类型：
  - **疑似对冲**：平均每天超过 300 笔 BTC 成交或 12 次平仓（像做市 / 套利），或做空的同时现货 BTC 达到空单一半以上。这类账户的仓位变化不进提醒，也不进跟单记录。
  - **样本不足**：统计期内平仓少于 10 次。
  - **方向性**：其余。
- 可跟条件：方向性、30 天已实现盈利、盈亏比 ≥ 1.2。
- 不判断真实身份：资金榜名字是昵称，只看战绩。

**② 纸面账户**（起始 $10,000）
- 进场：可跟的大户开仓、反手，或我们空仓时它加仓 ≥ 25%。在下一次采集按 Coinbase 价成交（最多晚 5 分钟），扣 0.05% 滑点和 0.045% 手续费。
- 每个大户 10%（$1,000），1x 不加杠杆，最多同时 10 笔。
- 离场：大户平仓或反手；单笔亏损 5% 止损，止损后要等它重新开仓才再跟。
- 每小时记录一次净值，和同期持有 BTC 对比；最大回撤一并记录。
- 参数可在 `config.json` 加 `"paper": {...}` 覆盖（键名见 `whaletrack.DEFAULTS`）。
- 观察满 30 天、至少 20 笔模拟成交、跑赢持有且最大回撤 < 10%，才讨论要不要真跟。

## 注意

- 外部触发偶尔也会延迟或失败；看门狗和网页的过期提示就是为此准备的。
- 仓库长时间没有人为活动时，GitHub 可能停用定时任务，到 Actions 页面重新启用即可。
