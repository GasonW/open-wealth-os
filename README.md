# Open WealthOS · Agent-Native 个人与家庭财务操作系统

> **不用手工填表，不用把身家交给云端 SaaS。**  
> **确定性本地核算引擎（纯 Python 标准库） × AI Agent 对话式引导与多模态入账 × 移动优先静态 HTML 看板 × 声明式周/月/年巡检。**

Open WealthOS 是一套**代码与个人数据彻底物理分离**的个人/家庭财务与投资管理系统。你可以把它装进任何常用的 AI Agent（T3 Code、Claude Code、Codex、Cursor、Antigravity、手机豆包等），通过自然对话、发截图、发手机录屏或发券商账单，在 10 分钟内点亮专属资产全景看板，并随数据积累自动解锁 XIRR、宽基超额收益、反事实复盘与六维账户诊断。

---

## 一、3 分钟快速上手（把这句话发给你的 AI Agent）

### 1. 安装引擎与 Agent Skill（仅需 Python 3.10+，零 `pip` 依赖）

```sh
git clone https://github.com/GasonW/open-wealth-os.git ~/.local/share/open-wealth-os
~/.local/share/open-wealth-os/scripts/install_cli.sh
~/.local/share/open-wealth-os/scripts/install_skill.sh
export PATH="$HOME/.local/bin:$PATH"
```

已按上面的方式安装过，**CLI 默认每 24 小时安全检查并自动升级引擎与 Skill**（仅在代码仓干净时执行 `ff-only`，绝不覆盖本地修改）；也可随时运行 `fin version` 查看版本、`fin upgrade` 手动升级，或 `fin config set-update --mode notify` 切为定期提醒模式。个人账本放在独立的工作区。新开终端时如果找不到 `fin`，请将 `~/.local/bin` 加入 PATH。

> 想先不填真实数据、看一套完整的合成演示家庭主页？运行两行即可体验：
> ```sh
> fin init ~/WealthDemo --demo
> fin --workspace ~/WealthDemo open
> ```

### 2. 直接在你的 AI Agent 对话框里开始（先看判断，再按需补全）

不用先填问卷、不用先列全家账户或配远端同步。直接把手里的一份材料发给 Agent（或说一句最近拿不准的财务决定）：
- **一段带费用的成交明细 / 券商结单** → 先算清总税费构成、小额订单占比与汇率折算影响；
- **两个及以上不同平台的持仓截图** → 先看跨账户合并后的真实排名变化与重复敞口；
- **一笔交易 + 一句买卖理由** → 直接核对当时判断与实际动作之间的矛盾；
- **一页基金/理财持仓截图** → 核对可比口径回本幅度与主题命名底层待核线索。

Agent 会加载内置的 [`skills/open-wealth-os/SKILL.md`](skills/open-wealth-os/SKILL.md) 及按需参考手册（`landing-blueprint` / `diagnostic-playbook` / `decision-review` / `redteam-audit-guardrails`），默认在 `~/WealthData` 静默落暂存草稿（确认后才入账；要求不写盘可走 `fin insight --stdin --ephemeral`），随你逐步补全材料再按需开启看板、私有 Git/飞书同步与定时巡检。

---

## 二、核心能力与设计亮点

### 0. 双入口体验：稳定家庭财务首页 × Agent 副驾（v0.2.0 新增）
聊天适合录入与思考，但不适合当总览页。Open WealthOS 将两者清晰解耦：
- **唯一稳定家庭主页（`<工作区>/家庭财务看板.html`）**：`fin init` 当场生成、每次记账/录入自动重建、页头带「生成于 HH:MM · 数据截至 · 版本号」；执行 `fin open [--tab 收支|持仓|保障|流水]` 一键浏览器直达，支持 `#收支` 等锚点深链；
- **「总览」首屏 + 待点亮能力版图**：打开即见净资产、本月收入/支出/结余、待办与最近专题分析存档；尚未录入的模块（**日常收支、住房公积金、房产房贷、家庭保单、证券持仓、专题分析**）以克制的「待补充」卡片展示，并附**一键「复制发给 Agent」**按钮，直观呈现平台全貌；
- **固定状态卡 + 分析归档**：`fin status --card` 输出跨 Agent 一致的固定 Markdown 状态卡；`fin note save` 将专题分析结论永久沉淀到首页，不再沉底聊天记录；
- **手机直达与可选 Obsidian**：默认走浏览器网页，手机端用 `fin home publish --to feishu|icloud` 一键发布；习惯用 Obsidian 的朋友可用 `fin init --obsidian <路径>` 按需同步为带编号目录；
- **版本感知与默认自动更新**：`fin version` / `fin upgrade` / `fin config set-update --mode auto|notify|off`，让朋友无感跟上最新能力（关掉自动拉取后转为定期升级提醒）。

### 1. 渐进式数据完备度（绝不伪造历史收益）
新朋友不需要一上来就翻出过去 5 年的交割单——哪怕只发几张当前余额与持仓截图，也能立刻用起来；系统按数据厚度自动分 4 级解锁能力，缺数据时明确标记 `insufficient_data` 与解锁路径：

| 阶段 | 最低数据要求 | 立即可用能力 |
| :--- | :--- | :--- |
| **Tier 1 · 截面体检态** | 各账户当前余额/净值快照 | 净资产与负债率、大类资产分布、现金安全垫、数据新鲜度 |
| **Tier 2 · 持仓浮盈态** | 补录期初持仓明细（`opening_balances.csv`）或场外理财/基金/积存金（`wealth_holdings.csv`） | 跨账户合并单票集中度、市场与币种敞口、持仓浮动盈亏 |
| **Tier 3 · 收益与宽基对标态** | 持续记录满 30 天，或补录历史出入金流水 | 组合与分账户年化 **XIRR**、年度 **Modified Dietz**、**同现金流宽基对比（Alpha 与超额盈利）** |
| **Tier 4 · 全量归因与反事实态** | 补录历史证券成交与分红流水 | **五项盈亏溯源**（价差/股息/利息/税费/汇兑）、**TWR vs XIRR 择时差**、**自动 Top-N 个股反事实复盘**与显性费率摩擦诊断 |

### 2. 多模态安全入账（Staging 防幻觉管道）
面对五花八门的券商与银行截图/录屏，Open WealthOS 采用 **「Agent 视觉提取 → `fin stage` 确定性核验 → 用户确认 → 崩溃安全原子提交」**：
- **算术勾稽校验 (`ARITHMETIC_MISMATCH`)**：拿截图显示的账户总资产核对提取出的持仓 + 现金之和，第一时间拦住“万元/元错位”或“长图漏截一行”；
- **期初 `T0` 纪元防火墙 (`PRE_OPENING_OVERLAP`)**：月中截图建账后，次月初再导入整月 PDF 结单时自动拦截 `<= T0` 的重叠成交/流水，杜绝双计；
- **一键撤销 (`fin stage undo <ID>`)**：提交前自动留存带 SHA-256 指纹的备份，录错了可原子回滚。

### 3. 一份账本，多端与多 Agent 协同（含手机豆包 & 飞书）
数据工作区与引擎代码彻底分离，支持按你的使用习惯自由组合：

| 你的使用场景 | 推荐方案 | 体验亮点 |
| :--- | :--- | :--- |
| **电脑 + 手机豆包 / 多 Agent 协同（主推）** | **私有 Git 主后端** + 可选 **飞书只读投影** | 无限行数、完整版本回滚、`raw/` 与密钥永不上云；引导结束自动生成 **Connect Card**，手机豆包与电脑随时共写同一份账本；不用 Obsidian 也能在手机飞书里看台账和在线 HTML 看板 |
| **纯手机豆包 / 不想碰 Git / 飞书重度用户** | **个人飞书主后端（`lark-cli`）** | 官方 `lark-cli auth login` 免手动建应用；核心轻量业务表双向同步至个人飞书多维表格（内置 1,500 行预警 / 2,000 行免费版保护），HTML 看板原地覆盖上传飞书云盘（收藏链接不变） |
| **纯电脑单机隐私派** | **纯本机模式**（可选 Obsidian） | 100% 离线留存本机，零外部网络同步 |

### 4. 打包「巡检机制」，而非写死别人的 Prompt
- **确定性内核、零后台 Token 消耗**：日/周/月/年四级巡检规则配置在 `config/patrol.json`，按你启用的模块过滤（不记账不报漏记，无保单不报缺保单）；
- **双模触发 + 休眠补跑**：既支持不装任何后台守护的 `fin status` 只读逾期提醒，也支持 `fin schedule install` 生成工作区隔离的 macOS `launchd` / Linux `crontab`；
- **轻量化触达**：原生支持本地报告、macOS 桌面通知、零密钥 Webhook（飞书机器人 / 企业微信 / Bark / Telegram）与可选 SMTP；
- **定性复盘挂钩**：你自定义的月度/年度复盘问题作为静态 `review_prompts` 附在报告中，唤起 Agent 对话时再结合确定性指标深度解读。

---

## 三、CLI 核心命令速查

> 未执行 `install_cli.sh` 时，可用 `python3 -B scripts/fin.py` 替代下文的 `fin`。

### 稳定家庭主页、专题存档与版本更新
```sh
fin open [--tab 总览|收支|持仓|保障|流水]     # 在默认浏览器一键打开唯一家庭财务首页
fin status --card                           # 输出跨 Agent 排版一致的固定家庭状态卡
fin note save --title "标题" --category 诊断 --summary "一句话结论" < note.md
fin note list                               # 查看已归档至首页的专题分析
fin home publish --to feishu|icloud         # 一键同步自包含网页首页至飞书云盘或 iCloud Drive
fin version [--check]                       # 查看当前版本与远端最新版本
fin upgrade [--check]                       # 手动安全升级引擎与 Skill（ff-only）
fin config set-update --mode auto|notify|off [--interval-hours 24]
```

### 工作区与动态建模
```sh
fin init ~/WealthData --set-default         # 初始化全新空白数据工作区（同步生成空态首页）
fin init ~/WealthData --obsidian <目录>     # 可选：同步初始化带编号的 Obsidian 财务目录
fin init ~/WealthDemo --demo                # 初始化含合成数据的演示工作区
fin workspace current                       # 查看当前激活的工作区
fin workspace use ~/WealthData              # 切换默认工作区

fin member add partner --name 伴侣 --role partner --insured
fin account add broker --name 常用券商 --owner self --kind brokerage --currencies CNY,HKD,USD --aliases 券商
fin asset add --market 港股 --code 01234 --name 样本股
fin config set-modules networth portfolio expenses insurance
fin config set-benchmarks SPY QQQ CSI300 VT
fin config set-profile --storage-backend local --single-stock-max-pct 25 --target-cash-buffer-months 6
```

### 上手引导、多模态 Staging 与六维诊断
```sh
fin onboard status                          # 查看 6 步 Checkbox 进度与 Tier 1-4 解锁状态
fin onboard complete profile_and_sync       # 核验并确认已完成步骤（未达标自动阻断）
fin onboard skip preferences                # 跳过可选步骤（仅后两步支持跳过）

fin stage create --file batch.json          # 暂存提取结果、运行带范围枚举核验并返回首条 feedback 洞察
fin stage preview <BATCH_ID>                # 复核暂存批次及隔离预览洞察
fin stage commit <BATCH_ID> --build         # 原子入账、返回增量 delta/撤回提醒并重算看板
fin stage undo <BATCH_ID>                   # 原子回滚该批次
fin insight                                 # 对当前工作区输出确定性事实与待核线索
fin insight --batch <BATCH_ID>              # 对暂存批次（含期初前历史成交）做隔离分析
fin insight --stdin --ephemeral             # 零写盘无痕试算，无需先初始化工作区

fin refresh-market && fin build             # 刷新行情并生成静态 HTML 看板
fin market-health                           # 离线查宽基报价日期、核对结果和异常原因
fin refresh-market --benchmarks-only && fin build  # 单独刷新宽基并重建看板
fin backfill-market                         # 预览持仓历史缺少的日行情，默认截至上周日
fin backfill-market --apply && fin build    # 只追加缺失报价，重新生成损益周线
fin networth-weekly --stocks-only           # 从首笔交易或期初持仓起逐周查股票与 ETF 损益
fin diagnose                                # 六维账户体检（流动性/集中度/宽基/择时/摩擦/健康度）
fin performance                             # 历年投入、XIRR、Modified Dietz 与宽基对照
fin counterfactual                          # 自动选取核心交易标的做反事实行为复盘
```

在「全家庭投资损益」中展开「股票与 ETF 历史损益」，可以按周查看当时的持仓价值、报价日期和变动来源。曲线按人民币金额展示，包含已实现损益、浮动损益与净分红。它只覆盖账本中有记录的持仓，无法从行情推断早期持仓、成本或银行余额。转仓和新增期初持仓处断开，缺少有效估值的周次留空。

补行情可以加 `--start YYYY-MM-DD` 和 `--through YYYY-MM-DD` 限定日期。命令按代码向腾讯财经查询未复权日线，按已记录的份额或克数向东方财富、上海黄金交易所查询基金单位净值和黄金收盘价。请求不带账户、数量或金额。预览只写本机行情缓存。任一标的请求失败时整批不入账，同日旧记录有差异时保留原记录并报告数量。按账本中的拆股和分红记录计算，请另行核对这些记录及历史汇率。

遇到长假，可在私有工作区的 `config/market_calendar.json` 按市场填写「最后交易日 → 休市截止日」映射，例如 `{"A股":{"2024-02-08":"2024-02-18"}}`。仅匹配该交易日的报价可以在休市期内继续使用，不补写虚构的交易日。

刷新会按交易所收盘时间检查持仓与宽基，并对照最近 45 天的两路宽基行情与派息。看板顶部展开「宽基行情」即可查看日期和差异。备源暂时不可用时标明单源，报价过期或两源有明确冲突时暂停对应的当期对比。详见[检查规则与六只 ETF 实测](MARKET_RESILIENCE.md)。

需要独立复测时，可在引擎目录运行 `python3 -B scripts/check_market_sources.py --benchmarks SPY QQQ`，只读对照两路公开行情和分红。该工具不读取账本，也不自动切换正式数据源。

### 多周期巡检与定时调度
```sh
fin patrol show
fin patrol configure --daily --weekly --weekly-weekday 1 --monthly --monthly-day-of-month 2 --annual
fin patrol configure --single-stock-max-pct 20 --channels local,macos_notification,webhook
fin patrol configure --add-prompt monthly "本月是否有计划外的冲动交易？"
fin patrol preview --cadence all            # 只读预览，不发通知不消费状态
fin patrol run --cadence due                # 运行到期巡检并支持休眠补跑与失败重试
fin patrol test-notify --channel webhook    # 测试通知通道连通性

fin schedule install --dry-run              # 预览系统定时任务并检测 macOS TCC 目录权限
fin schedule install                        # 安装工作区隔离的 launchd / crontab
fin schedule status / uninstall
```

### 私有 Git 跨 Agent 协同与飞书个人空间
```sh
# 私有 Git 主后端（切勿使用公开仓库，禁止在 URL 嵌入密码或 Token）
fin remote init-git --url "<PRIVATE_REPO_URL>" --branch main
fin remote status / pull / push
fin connect-card --target doubao            # 生成手机豆包/Claude/Codex/T3 接入指南

# 第二台设备或云沙箱接入
fin remote connect-git --url "<PRIVATE_REPO_URL>" --dir ~/WealthData --set-default

# 飞书个人空间（优先官方 lark-cli：npm install -g @larksuite/cli@latest && lark-cli auth login --recommend）
# ⚠️ 严禁将私人财务同步至公司或组织飞书空间！
fin feishu doctor
fin feishu bind --mode mirror --base-url "<PERSONAL_BASE_URL>" --folder-token "<FOLDER_TOKEN>" --space-type personal
fin feishu push --dry-run
fin feishu push                             # 同步核心业务表 + 原地覆盖上传 HTML 看板
fin feishu push --dashboard-only            # 仅刷新飞书云盘里的在线 HTML 看板
fin feishu pull                             # 飞书主后端（mode=primary）写前拉取
```

---

## 四、工作区寻址与技术规范

1. **工作区定位优先级**：`--workspace DIR` → 环境变量 `WEALTH_OS_HOME` → 当前目录向上查找 `.wealth-os.json` → `~/.config/open-wealth-os/current` → 仓库内兼容回退。
2. **配置与账本格式**：新工作区统一使用标准 JSON（`config/*.json`），向下兼容读取旧版 `.yaml` 后缀的 JSON 配置；首版汇总展示币种为 `CNY`（底层保留 USD/HKD/CNY 原币精度，所有新建表使用 `amount + currency` 中性列）。
3. **期初与场外资产表**：
   - `ledger/opening_balances.csv`：支持 `holding / cash / mmf / account_nav`，与真实交易历史彻底隔离；
   - `ledger/wealth_holdings.csv`：支持 `unit_quote`（基金份额/积存金克数）、`snapshot_bridged`（投顾组合净值+净申赎+穿透权重）、`manual_value`（银行理财/固收）。
4. **崩溃安全与隐私门禁**：
   - 多表写入持有工作区文件锁并在 `state/` 持久化事务日志，异常中断下次自动回滚恢复；
   - 敏感凭据一律通过环境变量或本机 `config/integrations.local.json`（已 `.gitignore`）提供，绝不入库；
   - 发行前运行 `scripts/check_release.sh` 执行全仓 PII 词表扫描、合成单测与可选黄金回归校验。

## 五、旧版私有实例迁移与验收

如果你是从早期个人版 `wealth-os` 迁移成为 Open WealthOS 的独立数据实例，请先在**只读副本**上完成迁移与逐分钱黄金回归验证，确认 0 误差后再切换日常入口：

```sh
# 1. 将旧仓财务数据无损迁移至独立新目录（默认关闭外部桥接与自动推送）
python3 -B scripts/migrate_legacy_workspace.py <OLD_DIR> <NEW_DIR> [--mapping PRIVATE_MAPPING.json]

# 2. 执行全量发布门禁（PII 扫描 + 合成单测 + 原账本只读副本黄金回归）
scripts/check_release.sh --source <OLD_DIR> --through YYYY-MM-DD [--mapping PRIVATE_MAPPING.json]
```

详细测试与验收记录见 [VALIDATION.md](VALIDATION.md)。
