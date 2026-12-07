# btc-watch

每 5 分钟抓取一次比特币公开市场数据，生成精简摘要，并在触发硬门槛时开 Issue 提醒（GitHub 会把 Issue 寄到你的 email）。每小时的 AI 巡检会读取 `data/digest.txt` 做判断。

这个 repo 只放公开市场数据，不放任何持仓或计划。

## 文件

| 文件 | 作用 |
|---|---|
| `collector.py` | 抓数据、算指标、检测异常、写摘要、开提醒 Issue（只用 Python 标准库） |
| `chainscan.py` | 远古币扫描：解析每个新区块，识别 P2PK 花费（中本聪时代和其他早期币），由 collector 调用 |
| `data/chain.json` | 扫描进度（已扫到的区块高度）和 30 天内的远古币花费记录 |
| `web/` | 看盘网页（GitHub Pages）：K 线和区间、AI 消息流、USDT、中本聪 / 远古钱包三个页签 |
| `data/web.json` · `data/feed.json` · `data/candles_1h.json` | 网页读取的数据：collector 每 5 分钟写 web.json 和 K 线，AI 每小时把结构化卡片追加到 feed.json |
| `config.json` | 支撑区、提醒价位、各种门槛和冷却时间，改这里就能调整 |
| `.github/workflows/collect.yml` | 每 5 分钟执行一次 |
| `data/digest.txt` | 给 AI 读的精简摘要 |
| `data/latest.json` | 最新一次的原始数值 |
| `data/state.json` | 7 天的历史样本、事件和冷却记录 |

## 数据来源（都是免费公开接口，不需要 API key）

- 价格与 K 线：Coinbase Exchange
- 资金费率、未平仓合约：Deribit、Hyperliquid
- DVOL：Deribit
- 恐惧贪婪指数：alternative.me
- USDT 价格与市值：DefiLlama
- Coinbase 溢价（近似）：Coinbase BTC-USD 对比 Kraken BTC-USDT
- 区块原始数据：mempool.space（备用 blockstream.info）

## 提醒规则（邮件和网页一致）

**🔴 立刻发邮件（开 Issue），网页同时响铃 / 弹通知：**
- 跌破三档限价：38,500、35,000、30,000
- 5 分钟跌超过 2%，或 1 小时跌超过 4%
- 跌破 30 日低点
- USDT 价格低于 $0.995，或 24 小时市值减少超过 1.2%
- 远古币被花费：带 Patoshi 挖矿特征（疑似中本聪）的 2009–2010 挖矿奖励，或单笔 ≥ 1,000 BTC 的早期 P2PK

**🟡 不单独发邮件，只记在网页「近 24 小时提醒」，由下一次 :33 的 AI 分析合并判断**（重要的话 AI 会发行动报告；每日简报会汇总）：
- 其他价位的跌破 / 站回、急涨
- Deribit 未平仓 1 小时减少超过 8%
- DVOL 24 小时上升超过 15（恐慌急升）
- 2013 年以前的其他 P2PK 被花费（包括没有 Patoshi 特征的 2009–2010 早期矿工挖矿奖励）

**自动核实**：每封 🔴 提醒发出后，collector 会立刻启动 `verify` 工作流（Opus），几分钟内把核实结果（排除 / 待定 / 属实 + 证据 + 要不要操作）回复在同一个 Issue 下，邮件里就是同一封的后续。同类提醒 20 分钟内最多核实一次。

**AI 邮件**：行动报告（要注意 / 要行动时，最多一小时一封）和每日简报（08:33）。网页在这两种报告到达时也会响铃。

同一类提醒有冷却时间，不会连续轰炸。网页设置里可以打开「🟡 事件也响铃」。

## 摘要格式（data/digest.txt）

```
#BTC v1 时间
P 现价 h1小时最高 l1小时最低 1h涨跌% 24h涨跌% 7d涨跌%
P5m 过去 1 小时每 5 分钟的收盘价（12 个）
D 最近 3 天日线：月日:o开h高l低c收
LOW30 30 日最低价@日期
ZONE 所在区（- 表示不在任何区） dA距 A 区上缘%
FR dr=Deribit hl=Hyperliquid 资金费率（每 8 小时，%） OIdr1h/OIdr24h/OIhl1h 未平仓变化%
DVOL 数值 24h变化
FG 恐惧贪婪指数
USDT px价格 mc市值 d1/d7 市值变化%
CBP~ Coinbase 溢价（近似，%）
EVT1h 过去 1 小时的事件（没有就不出现）
ERR 这次抓不到的数据源
```

## AI 巡检（analyze workflow，每小时 :33）

- 平常用 Sonnet 分析；如果判断需要用户行动，会自动改用 Opus 复核一次；东京时间 08:33 的每日简报直接用 Opus。
- 数据摘要和最近几次报告会直接附在指令里，AI 不必再花额度去读文件；AI 只需要上网查新闻、ETF、交易所净流量等摘要没有的数据。
- 需要行动的报告和每日简报会开 Issue（标签 `report`），GitHub 会寄 email；平常的报告只写进 `data/reports/YYYY-MM-DD.md`。
- 执行失败时会开 Issue（标签 `error`，6 小时内最多一次），日志在 `data/runs/last_analyze.log`。
- 这个 repo 是公开的：报告里的「你的持仓」那一节在写进日志和 Issue 之前会被删掉。

### 背景文件（data/context.md）

AI 判断时参考的事件背景、市场背景和事件日历都放在这里。每天的每日简报跑完后，Opus 会更新它：只把已证实的事实写进「已证实」，传言放进「未证实、监视中」，日历补齐到未来约 8 周。脚本会检查标题、长度（不超过 7,000 字）和是否混入个人持仓，不合格就不替换。每次修改都有 git 记录，可以随时还原。

### 需要设置的两个密钥（Settings → Secrets and variables → Actions → New repository secret）

| 名称 | 内容 |
|---|---|
| `CLAUDE_CODE_OAUTH_TOKEN` | 在自己的电脑上执行 `claude setup-token` 得到的令牌（约一年有效） |
| `PLAN_CONTEXT` | 持仓与计划的文字说明（只存在密钥里，不会出现在 repo 中） |

## 定时触发

GitHub 自带的定时任务在这个仓库上只有大约每 6 小时触发一次，所以改由 **cron-job.org** 准时触发：
- `btc-watch collect`：每 5 分钟，POST `…/actions/workflows/collect.yml/dispatches`，body `{"ref":"main"}`
- `btc-watch analyze`：每小时第 33 分（Asia/Tokyo），POST `…/actions/workflows/analyze.yml/dispatches`，body `{"ref":"main","inputs":{"mode":"auto"}}`
- 请求头：`Authorization: Bearer <细粒度令牌，只限本仓库、Actions 读写>`、`Accept: application/vnd.github+json`、`X-GitHub-Api-Version: 2022-11-28`、`Content-Type: application/json`
- 令牌 2027-12-06 到期，需要提前更换。collect 保留 GitHub 自带排程当备份；analyze 只由 cron-job.org 触发。

## 看盘网页

地址：https://jojocatgod.github.io/btc-watch/

- 第一次需要开启：Settings → Pages → Build and deployment → Source 选 **GitHub Actions**，然后在 Actions 里手动运行一次 `pages`。
- 网页直接读取 repo 里的 `data/*.json`（raw.githubusercontent.com，约 5 分钟缓存），所以数据每 5 分钟更新时不需要重新部署；只有改 `web/` 里的文件才会重新部署。
- K 线直接从 Coinbase 读取，读不到时 1H 周期改用 `data/candles_1h.json`。
- 声音提醒和浏览器通知要在「设置」里打开（浏览器规定必须先点一下才能出声）。
- 网页不显示任何持仓信息。

## 确认 email 通知是开着的

1. 在这个 repo 页面右上角点 **Watch**，选 **All Activity**（或至少勾选 Issues）。
2. 到 GitHub 的 **Settings → Notifications**，确认 **Watching** 那一项勾了 **Email**。

## 手动执行一次

到 **Actions → collect → Run workflow**。

## 注意

- GitHub 的 5 分钟排程不保证准时，忙的时候可能延迟。
- 如果 repo 长时间没有人为活动，GitHub 可能会停用定时任务，到 Actions 页面重新启用即可。
