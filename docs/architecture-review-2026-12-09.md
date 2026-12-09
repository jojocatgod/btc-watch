# btc-watch 功能、鏈路與架構評估（2026-12-09）

> 依 12/6–12/9 的實際運行記錄整理。原始評估為只讀分析；文末「後續」記錄已落地的改動。

整體架構可行且已穩定運轉（12/7 晚起收集 100% 準時），最大的問題不在架構，而在三處：中本聰提醒幾乎全是誤報、跳過 AI 的機制幾乎不生效、多個工作流同時往同一批檔案提交。

## 架構

```
cron-job.org（主觸發）                 GitHub schedule（週一回測、週複盤；collect 備用，常延遲）
  ├─ 每 5 分鐘 → collect（零 token）──🔴──→ verify（Opus 核實）
  └─ 每小時 :33 → analyze（Sonnet／Opus）   backtest（週一 03:17，零 token）   weekly-review（記憶庫，週一 04:13，Opus）
                 ↓ 四個寫入工作流都推到同一個 main 的 data/ ↓
        web.json · digest.txt · feed.json · verified.json · backtest.json · reports/ · runs/
                 ↓                                         ↓
     GitHub Issue → 郵件                          網頁（GitHub Pages，讀 raw JSON）
```

## 功能清單

| 頁簽 | 主要內容 |
| --- | --- |
| 看板 | 即時價格（依基準紅綠）、1h/24h/7d、30 日低、到 A/B/C 區距離、宏觀節點倒數；K 線（區間色帶、限價線、30 日低、成交量、提醒與 AI 歷史圖層）；最新 AI 判斷＋更早判斷（含「未呼叫 AI」）；近 24 小時提醒（核實狀態、每條可點詳情）；右側輪播卡（言論、密碼學、交易信號匯總、USDT、政府持倉、資金流、大戶、遠古錢包、宏觀／機構／礦工） |
| 交易信號 | 盤面圖（15m/30m/1H/4H/1D）＋關鍵價位線；策略及概率手風琴（進場/止損/止盈、①② 確認點、主路徑與分叉）；當前趨勢（4H 盤面、多週期、SMC）；止跌 6 條／上攻 6 條；信號歷史與關鍵價格節點；現貨/合約、做多/做空篩選 |
| USDT 危機 | 錨定狀態、市值與 24h/7d 變化、7 天走勢（0.999／0.995 線）、相關消息 |
| 中本聰 / 遠古錢包 | 區塊掃描器狀態、24h 區塊柱、中本聰約 2.2 萬地址網格、遠古幣動向（按 AI 核實分類） |
| 大戶跟單 | Hyperliquid 20 位大戶統計、動作與模擬成交、紙面淨值（$10k，每人 $1k，1 倍，5% 止損）、「何時考慮真跟」門檻 |
| 策略池 | 每週回測出的組合，每時間級別 40 個，按共振核心分組；盤面小頁簽（樣本 ≥10 才按該盤面 R 排序）、檔位／時間級別／強指標篩選、升降級標記、點成員畫線 |
| 設定（存瀏覽器） | 系統狀態；聲音、瀏覽器通知、🟡 也響鈴；紅綠基準、輪播秒數、高亮色、自動刷新；圖表週期與圖層；背景景深；恢復預設 |

## 邏輯鏈路

1. **收集（每 5 分鐘，零 token）**：cron-job.org 觸發 `collect.yml` → `collector.py`。
    1. 價格與 K 線（Coinbase）、資金費率／OI／DVOL（Deribit、Hyperliquid）、恐懼貪婪（alternative.me、CMC 每 30 分）、USDT（DefiLlama、CoinGecko）、RSS 新聞與言論＋機器翻譯、美國政府地址、宏觀日程。
    2. `chainscan.py` 逐塊掃新區塊找 P2PK 花費；`whaletrack.py` 每小時更新大戶名單、每 5 分鐘輪讀 2 人成交並跑紙面跟單。
    3. `extras.py`：礦工收益（30 分）、美債 10 年與美元指數（6 小時）、CFTC CME 淨頭寸（12 小時）。
    4. `signals.py` 算盤面、多週期、SMC、止跌／上攻、策略與關鍵價位；`combos.evaluate_all` 算策略池即時狀態。
    5. 規則判斷產生 🟡／🔴 事件（帶冷卻）→ 🔴 開 Issue（GitHub 寄信）並派發 verify。
    6. 寫 `web.json`、`digest.txt`、`whales.json`、`chain.json`、`candles_1h.json`、`state.json`，提交推送。
2. **核實（🔴 觸發，Opus）**：`verify.yml` 讀 digest＋背景＋計劃，聯網查證，判「排除／待定／屬實」，回覆同一個 Issue，寫 `verified.json`。
    - 補漏：收集端每次檢查 48 小時內沒有結論的 🔴，補派一個；同一 Issue 最多 3 次、30 分鐘內不重派。
    - 複查：每小時分析會重看「待定」的核實，結論變了就更新並回覆 Issue。
3. **每小時分析（:33，平時 Sonnet）**：`analyze.yml` → `run_analyze.sh`。
    1. 在臨時目錄跑一次 collector 取最新快照（不開提醒）。
    2. `skip_check.py` 判斷能否跳過；最長 3 小時必跑。
    3. 讀私密計劃（唯讀令牌，失敗退回 Secrets 備用），只在記憶體使用並遮罩。
    4. Sonnet 寫報告與卡片；判為「行動」→ Opus 複核；08:33 JST 改為 Opus 每日簡報並重寫 `context.md`。
    5. `post_report.py`：寫 `reports/`、`feed.json`；行動報告與每日簡報開 Issue；失敗開 error Issue（6 小時一次）。
4. **回測（每週一 03:17 JST，零 token）**：`backtest.py`，約 6 年 Coinbase 1H，策略與模組組合、5 份打亂歷史測運氣，寫 `backtest.json`。
5. **週複盤（每週一 04:13 JST，Opus）**：私密記憶庫的工作流拉回測結果，寫策略日誌並開 Issue。只記錄不改程式。
6. **網頁**：`pages.yml` 只在 `web/` 改動時部署；網頁從 raw.githubusercontent 讀 `data/*.json`，價格走 Coinbase WebSocket（斷線改 5 秒輪詢 REST）。

## 排程總表

| 任務 | 觸發方式 | 頻率（JST） | 用 AI | 寫入 |
| --- | --- | --- | --- | --- |
| collect | cron-job.org（主）＋ GitHub schedule（備用） | 每 5 分鐘 | 否 | `data/` |
| analyze | cron-job.org | 每小時 :33；08:33 每日簡報 | Sonnet；行動複核與日報 Opus | reports、runs、context、feed、verified |
| verify | collector 派發（🔴 當下＋補漏） | 不定期，同類 20 分鐘最多一次 | Opus | reports、runs、verified |
| backtest | GitHub schedule | 每週一 03:17 | 否 | backtest.json |
| weekly-review（記憶庫） | GitHub schedule | 每週一 04:13 | Opus | 策略日誌＋Issue |
| pages | push 到 `web/` | 改網頁時 | 否 | GitHub Pages |
| test-email | 手動 | 需要時 | 否 | 測試 Issue |

## 通知規則

郵件只有一個管道：機器人開 GitHub Issue，GitHub 寄信；🟡 只上網頁，由下一次 AI 判斷。

| 級別 | 觸發條件 | 發到哪 | 冷卻 |
| --- | --- | --- | --- |
| 🔴 | 跌破三檔限價 38,500／35,000／30,000 | Issue（郵件）＋網頁響鈴＋自動 Opus 核實 | 6 小時 |
| 🔴 | 5 分鐘跌 >2% 或 1 小時跌 >4% | 同上 | 1 小時 |
| 🔴 | 跌破 30 日低點 | 同上 | 4 小時 |
| 🔴 | USDT <0.995 或一天市值減少 >1.2% | 同上 | 3 小時 |
| 🔴 | 單筆 ≥1,000 BTC 遠古 P2PK 被花費；Patoshi 特徵 24h 累計 ≥500 BTC（12/9 起，單筆 Patoshi 為 🟡） | 同上 | 每筆／24 小時 |
| 🔴 | 美國政府地址轉出 ≥1 BTC | 同上 | 1 小時／地址 |
| 🔴 | 上漲 UP：消息澄清＋站回 58,890 | 同上 | 24 小時 |
| 🟡 | 其他價位穿越、急漲、OI 1h −8%、DVOL 24h ≥+15、早期 P2PK 花費、大戶開平倉／翻向／增減 >25%、政府流入 ≥100 BTC、宏觀節點前 24h/1h | 網頁＋下次 AI | 1–6 小時 |
| 🟡 | 錯過 MISS、USDT 0.997、USDT 單日增發 ≥10 億美元、共振就緒 SIG | 同上 | 3–24 小時 |
| 報告 | 行動報告（經 Opus 複核）、每日簡報 08:33 | Issue（郵件）＋網頁 | — |
| 核實結果 | verify 完成、每小時複查改判 | 回覆原 Issue；排除加標籤 | — |
| 系統 | 收集間隔 ≥30 分鐘、AI 分析失敗、週複盤缺密鑰、觸發令牌 30 天內到期 | Issue（郵件） | 6 小時；到期每週 |

## 資料存放

| 檔案 | 誰寫 | 誰讀 |
| --- | --- | --- |
| `web.json`、`whales.json`、`candles_1h.json`、`chain.json`、`latest.json` | collect | 網頁 |
| `digest.txt` | collect | analyze、verify |
| `state.json` | collect | collect |
| `feed.json` | analyze | 網頁、analyze |
| `reports/日期.md` | analyze、verify（追加） | analyze、人 |
| `context.md` | analyze 每日簡報 | analyze、verify |
| `verified.json` | verify、analyze 複查 | collect、網頁、skip_check |
| `runs/usage.jsonl` | analyze、verify（追加） | 人、系統狀態 |
| `runs/last_ai.json`、`last_analyze.*`、`fail_state.json`、`plan_source.txt` | analyze（plan_source 兩者都寫） | analyze、人 |
| `backtest.json` | backtest | collect、網頁、週複盤 |

## 架構評估（12/9 當時）

運行數據（12/6–12/9）：collect 474 次，12/7 21:57 JST 起沒有一次間隔超過 10 分鐘（之前觸發未穩定時最長斷 6.8 小時）；analyze 40 次全部成功；verify 14 次失敗 1 次（YAML 截斷）；🔴 Issue 14 個，其中 13 個是「Patoshi 特徵挖礦獎勵被花費」，已核實的全部判「排除」。

| 類別 | 發現 | 影響 |
| --- | --- | --- |
| 誤報 | Patoshi 判定只看區塊 nonce 低位元組（其他礦工約 1/5 也符合），卻直接定 🔴 | 每次一封郵件＋一次 Opus 核實，「狼來了」 |
| 成本 | 跳過 AI 幾乎不生效：12/7 起 hourly 約 37 次只跳過 3 次（推測主因是 RSS 每小時有新連結、「有待定核實」也強制跑） | 每天約 22 次 Sonnet |
| 成本 | 自動化本身一天折算約 $5（Sonnet 約 $3.2、Opus 約 $1.8） | 最該省的是 Opus 誤報核實 |
| 提交競爭 | analyze 與 verify 並行時都追加 `usage.jsonl`、`reports/`，也都改 `verified.json` | #20 曾被 Opus 核了 5 次 |
| 提交競爭 | collect 推送失敗不報錯 | 資料可能靜默丟失 |
| 單點故障 | cron-job.org＋一個令牌觸發 collect 與 analyze；看門狗在 collect 裡 | collect 完全不跑時只能等稀疏的備用排程來報；analyze 停了沒有提醒 |
| 單點故障 | 一個 Claude 令牌供 analyze、verify、週複盤；郵件只靠 Issue | 令牌失效時 AI 全停 |
| 排程依賴 | 週複盤 04:13 假設 03:17 回測已完成，兩者都用常延遲的 GitHub schedule | 可能複盤到舊回測 |
| 可觀測性 | 缺一個總覽（各工作流最後狀態、今日 AI 次數與跳過率、核實積壓） | 出問題要翻倉庫才知道 |
| 品質 | `tests/` 沒有任何工作流在推送時跑 | bug 推上去才發現 |

## 改進建議（按優先級）

1. **P0 止住 Patoshi 誤報**　✅ 12/9 已上線
2. **P0 讓跳過真正生效**　✅ 12/9 已上線
3. **P0 根除提交衝突**　✅ 12/9 已上線（改用合併規則，見後續）
4. P1 加一個推送前測試工作流（tests＋actionlint）
5. P1 補上「分析停了」的看門狗；verify 連續失敗也開 Issue
6. P1 週複盤先確認本週回測已完成再跑
7. **P2 健康狀態卡**　✅ 12/9 已上線
8. P2 第二個觸發來源，`web.json` 過期就補觸發
9. P3 `data/` 移到單獨分支、定期壓縮歷史
10. P3 隱私過濾補上小於 1000 的金額

## 後續（12/9 已落地）

- Patoshi 特徵單筆改 🟡；24h 累計 ≥500 BTC 才出一次 🔴；網頁中本聰橫幅只認 🔴。
- `skip_check`：大戶增減、小額早期 P2PK 不單獨喚醒；一般新聞累計 ≥3 條才喚醒（USDT／遠古幣新聞與言論照舊）；待定核實只在新出現時強制一次。
- 提交衝突：沒有拆檔，改用 `.gitattributes` 合併規則（`usage.jsonl`、`reports/*.md` union；`verified.json` 按鍵合併；`plan_source.txt` 取推送方），collect 改用 `commit_push.sh`。
- 健康狀態：collect 寫 `web.json.health`，點頂欄「數據」膠囊打開設定面板的「系統狀態」。
- 頂部頁簽改單行平滑橫向捲動（邊緣淡出＋左右箭頭）、首頁鍵與鍵盤 Home 回看板。
