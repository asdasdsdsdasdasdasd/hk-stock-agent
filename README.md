# HK Stock Agent

港股异动情报工具：价格波动超阈值时，抓取新闻/评论，归因可能原因，给出短期情景（偏多/偏空/中性），并列出未来可能影响股价的事件。

**不是交易机器人。不做点位预测。每条原因尽量绑来源链接。**

## What it does

1. 读 `config.json` watchlist（港股 + 韩股等）
2. 拉现价 vs 前收，并对比基准（恒指 / 韩综）
3. **美股隔夜领先**：Nasdaq、10Y、KWEB/FXI/SOXX + 每只股票的 ADR/同业（如 SKHY/MU、BABA、BYDDY）
4. **社交情绪**：X/Twitter + 微博/雪球 + 港股论坛（Brave + Google + Nitter 尽力而为）
5. **券商研报**：Brave 搜研报/PDF，能下则抽 PDF 正文摘要（付费墙会缺）
6. 新闻加宽：Yahoo + 多语言 Google News + 主题词（库存/HBM/财报）+ AASTOCKS
7. 未来事件：业绩/除净 + 宏观窗口
8. DeepSeek 归因；隔夜 `risk_off_hard` 时禁止「亚洲收盘翻红→偏多」
9. 写入 `output/` 与可选 `evaluations/`

## Setup

```bash
cd hk-stock-agent
python3 -m pip install -r requirements.txt
cp config.example.json config.json
# edit watchlist / trigger_pct / llm.model as needed
```

LLM 默认用 **DeepSeek API**：

```json
"llm": {
  "base_url": "https://api.deepseek.com/v1",
  "api_key_env": "DEEPSEEK_API_KEY",
  "use_openclaw_key": true,
  "model": "deepseek-chat",
  "enabled": true
}
```

Key 读取顺序：
1. 环境变量 `DEEPSEEK_API_KEY`
2. 若 `use_openclaw_key`：复用 `~/.openclaw/openclaw.json` 里已配置的 DeepSeek key

没有 API / 想纯启发式：

```bash
python3 run.py --no-llm --force --symbol 0700
```

## Run

```bash
# 只分析触发阈值的股票
python3 run.py

# 强制分析某只（无视阈值）
python3 run.py --force --symbol 0700

# 多只
python3 run.py --force --symbol 0700 --symbol 9988

# 不用 LLM
python3 run.py --no-llm --force --symbol 0700
```

等价：

```bash
python3 -m hk_stock_agent --force --symbol 0700
```

## Cron（盘中轮询）

港股交易时段每 15 分钟扫一次示例：

```cron
*/15 9-16 * * 1-5 cd /mnt/d/openclaw/hk-stock-agent && python3 run.py >> logs/cron.log 2>&1
```

## Output

- `output/0700_HK_latest.md` — 人类可读报告
- `output/0700_HK_latest.json` — 结构化数据
- 每次运行另存时间戳副本

报告字段：价格异动、likely reasons（带 URL）、short_term_bias、action_hint（`hold|reduce|add|wait`）、future events、原始新闻列表。

### Freeze for later evaluation

```bash
python3 run.py --force --symbol 1211 --symbol 9880 --eval byd-ubtech
```

Creates `evaluations/<timestamp>_byd-ubtech/` with:
- per-symbol `.md` / `.json`
- `manifest.json` (bias + price snapshot + empty outcome fields)
- `SCORECARD.md` (fill +1d / +5d later)

## Config knobs

| Key | Meaning |
|---|---|
| `watchlist` | 股票代码 + 中文别名（改善新闻检索） |
| `trigger_pct` | 绝对涨跌触发阈值 |
| `relative_trigger_pct` | 相对恒指偏离触发 |
| `event_horizon_days` | 未来事件窗口 |
| `llm.enabled` | 关则纯启发式 |

## Honesty rules

- `short_term_bias` 只有 bullish / bearish / neutral，**没有涨跌幅预测**
- 找不到新闻时允许输出「原因不明 / 跟随大市」
- `action_hint` 是情景建议，不是下单指令
