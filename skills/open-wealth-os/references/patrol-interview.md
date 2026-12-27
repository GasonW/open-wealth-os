# Open WealthOS · 巡检与提醒访谈指南（打包机制，非写死 Prompt）

每个人的投资风格和关注重点都不一样：定投宽基的人不想被日内波动打扰，重仓个股的人想盯紧止盈止损锚点，忙工作的人只想要每月一次的净资产与现金流体检。

你的职责是**帮用户把“我想监控什么”翻译成确定性的 `config/patrol.json` 规则 + 可选的静态复盘问题**，而不是套用别人的模板。

---

## 第一步：轻量 3 问（先聊目的，再谈频率）

用自然对话问用户：

> 这套系统自带**日 / 周 / 月 / 年**四级自动巡检（后台纯本地确定性计算，**不耗大模型额度、无事不打扰**）。
> 1. **你最怕错过哪类事？**
>    - 盯着某几只核心股票的加仓/减仓/止损价位或财报日期？
>    - 盯资产配置走偏、单只股票仓位过高？
>    - 盯账户很久没更新余额、保单快到期续保？
>    - 盯每月花超预算、或者每季度/每年算一次真实 XIRR 和跑赢宽基没有？
> 2. **希望什么频率汇总给你？** 比如平时有事才提醒 + 每周一早上出周报 + 每月 2 号出月报 + 每年初出年度总检？
> 3. **你希望提醒怎么送达？**
>    - 最省心：**下次和我聊天时自动提示逾期巡检**（零后台配置）；
>    - 主动推送：macOS 桌面通知，或接一个**飞书群机器人 / 企微机器人 / Bark / Telegram Webhook**（填一行链接就能推手机）。

---

## 第二步：把用户诉求编译为确定性规则

将用户的自然语言偏好映射到 `fin patrol configure`：

```bash
# 示例：开启日度异动 + 每周一早 9 点周报 + 每月 2 号月报 + 每年 1 月 3 日年报
fin patrol configure \
  --enabled-domains portfolio_risk,stock_watchpoints,data_freshness,reconcile_audit \
  --daily --daily-times 09:30,16:35 \
  --weekly --weekly-weekday 1 --weekly-time 09:00 \
  --monthly --monthly-day-of-month 2 --monthly-time 09:30 \
  --annual --annual-month 1 --annual-day 3 --annual-time 10:00 \
  --single-stock-max-pct 25 \
  --allocation-drift-pct 5 \
  --holding-drawdown-alert-pct -20 \
  --weekly-networth-anomaly-pct 4 \
  --min-cash-buffer-months 6 \
  --policy-renewal-advance-days 30,14
```

### 挂载用户专属定性复盘问题（`review_prompts`）
如果用户有自己关心的周期性思考题（例如：“每月问我一次有没有冲动买题材股”、“每年底复盘一次要不要提前还房贷 / 检视公司期权占比”），通过 `--add-prompt` 存入静态元数据：
```bash
fin patrol configure --add-prompt monthly "本月有没有计划外的冲动交易或低效小额消费？"
fin patrol configure --add-prompt annual "结合今年 XIRR 与宽基对比，明年是否需要调高宽基指数占比？"
```
> **关键边界**：后台跑 `fin patrol run` 时绝不调用大模型，仅把这些定性问题附在巡检报告末尾；当用户打开 Agent 对话做月度/年度复盘时，再由你读取 `fin patrol preview` / 报告中的确定性指标，结合这些问题和用户展开深度讨论。

---

## 第三步：配置触达通道与定时调度

1. **先做一次只读预演（不发通知、不消费状态）**：
   ```bash
   fin patrol preview --cadence all
   ```
   把会触发的信号和报告样张展示给用户看，确认阈值不吵也不漏。

2. **配置通知渠道**：
   - 仅本地看报告 / 聊天时提醒：`--channels local`
   - 加 macOS 桌面通知：`--channels local,macos_notification`
   - 加手机 Webhook（飞书机器人 / 企微 / Bark / Telegram）：
     引导用户将 Webhook URL 写入环境变量（如 `WEALTH_OS_WEBHOOK_URL`）并在 `config/integrations.local.json`（已被 `.gitignore` 忽略）中登记引用，再运行：
     ```bash
     fin patrol configure --channels local,webhook
     fin patrol test-notify --channel webhook
     ```

3. **开启定时调度（按需）**：
   - **被动兜底（默认自动生效）**：哪怕不装后台定时任务，每次用户聊天执行 `fin status` 时，引擎都会只读检测是否有逾期的周/月/年巡检并温和提示。
   - **本机自动定时（macOS LaunchAgent / Linux crontab）**：
     ```bash
     fin schedule install --dry-run   # 先预览并检查 macOS 目录权限（TCC）
     fin schedule install             # 确认后正式安装，支持休眠补跑
     ```
     > 若工作区位于 `~/Documents`、`~/Downloads`、`~/Desktop` 或 iCloud 目录，macOS 后台任务可能触发 TCC 权限拦截，请提前提醒用户把数据目录放在 `~/WealthData` 或授权终端磁盘访问权限。
   - **Agent 平台原生定时任务**（如 T3 Code / Claude / OpenClaw 定时调度）：也可以直接由宿主平台按周期定时执行 `fin patrol run --cadence due` 并把报告发给用户解读。

---

## 提醒去重与失效收口原则

- 同一条已解释、已跳过或已被新材料解决的异常线索，不得在每次对话或每次巡检中反复推送制造噪音；
- 仅当出现新的区分性事实、市场价格突破新阈值或达到真实到期日节点时，才重新触发对应提醒。
