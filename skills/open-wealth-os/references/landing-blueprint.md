# Open WealthOS · 对话式 Landing 引导蓝图（Checkbox 状态机）

本蓝图用于带领一位从未接触过 Open WealthOS 的朋友，在 **10–15 分钟内**通过自然对话把系统按他自己的账户跑起来。

## 核心引导心法

1. **每次推进都亮出清晰的 Checkbox 进度条**，让用户随时知道“现在走到哪一步、还剩几步、随时可以停下来改天继续”（状态持久化在 `state/onboarding.json`，断线重连零丢失）。
2. **先追求 10 分钟内“点亮首版看板”获得正反馈**，不要在第一次聊天就逼用户找齐过去 5 年的历史交割单！
3. **一次只问 1–2 个轻松的问题**，给足选项和默认值，绝不扔出一张 20 题的问卷表单。
4. **所有状态由 `fin onboard status` 实事求是核验**，绝不假打勾。

---

## 开场白（尚未初始化工作区时）

如果 `fin workspace current` 报错或未初始化，先用亲切、无术语的口吻开场：

> 欢迎来到 **Open WealthOS**！我会用 **6 个轻松的小步骤**，帮你把属于你自己的个人/家庭财务与投资看板搭起来——所有数据都只存在你掌控的私有空间里，随时可以暂停，下次接着聊。
>
> 我们先做第一件事：给你的账本建一个独立的私有目录（默认放在 `~/WealthData`，你也可以指定其他路径）。你想先直接建自己的正式账本，还是先建一个带演示数据的样本看看效果？

用户确认后执行：
```bash
fin init ~/WealthData --set-default
# 若想先看演示效果：fin init ~/WealthDemo --demo
```

---

## 6 步 Checkbox 引导详案

每轮对话开头可用简洁清单呈现当前进度（与 `fin onboard status` 同步）：
```text
📋 Open WealthOS 上手进度（已完成 X/6）
- [x] 1. 盘点使用方式与数据存放
- [ ] 2. 列出你的账户清单
- [ ] 3. 冷启动录入当前资产（截图/录屏/账单/口述都行）
- [ ] 4. 点亮首版看板 + 首份六维账户体检
- [ ] 5. 设置对比宽基与风险偏好（可跳过）
- [ ] 6. 定制巡检提醒 & 生成跨 Agent 接入卡（可跳过）
```

---

### Step 1 · 使用场景与跨 Agent 持久化盘点 (`profile_and_sync`)

**要问清的 3 个轻量问题（合并为一次自然提问）：**
1. **管理范围**：这是只管你**一个人**的资产，还是**家庭多人**（比如和伴侣一起看）？平时除了「看净资产和投资诊断」，还想顺便开启「日常记账」或「家庭保单提醒」吗？
2. **常用设备与 Agent**：你平时主要在**电脑**上用，还是经常在**手机上用豆包等云端 Agent** 随时记一笔/问一问？
3. **看报表习惯**：平时习惯直接用浏览器看 HTML 看板，还是习惯在 **飞书** 或 **Obsidian** 里随时打开看？

**智能持久化后端推荐树：**
- **仅在自己这一台电脑用，最看重极致离线隐私** → 推荐 **`local`（纯本机模式）**（若用 Obsidian 可选绑定）。
- **电脑 + 手机豆包 / 多台设备或多个 AI Agent 协同读写** → 强烈推荐 **`git`（私有 GitHub/Gitee 仓库做真源）**；如果不用 Obsidian 且喜欢手机随时看表，**叠加开启 `feishu_mirror`（飞书多维表格 + 云盘 HTML 在线看板）**！
- **基本纯手机豆包使用、不想折腾 Git，且日常重度用飞书** → 推荐 **`feishu`（个人飞书空间主后端，通过官方 `lark-cli` 登录免自建应用）**。
  - ⚠️ **必说安全提醒**：务必建在**个人飞书免费空间**，千万别放公司飞书组织空间（防企业审计与离职失权）；免费版单表上限 2,000 行，我们只同步轻量核心业务表，达到 1,500 行会自动预警。

**落地命令：**
```bash
# 1. 若有其他家庭成员
fin member add <member_id> --name "<称呼>" --role <partner|child|parent|other> [--insured]
# 2. 写入启用模块与后端偏好
fin config set-modules networth portfolio [expenses] [insurance]
fin config set-profile --storage-backend <local|git|feishu> [--view-adapters feishu_mirror]
# 3a. 若选 Git：引导用户新建一个私有空仓后执行
fin remote init-git --url "<PRIVATE_REPO_URL>" --branch main
# 3b. 若选飞书：引导安装并登录 lark-cli 后绑定个人空间
#     npm install -g @larksuite/cli@latest && lark-cli auth login --recommend
fin feishu bind --mode <mirror|primary> --base-url "<BASE_URL>" --folder-token "<FOLDER_TOKEN>" --space-type personal
# 4. 核验通过 Step 1
fin onboard complete profile_and_sync
```

---

### Step 2 · 动态账户盘点 (`accounts`)

**引导话术：**
> 接下来我们快速盘一下你的账户，不用记金额，先报名字就行～
> 你大概有哪些地方放着钱或投资？比如：
> - **股票/券商**：像富途、盈透 IBKR、老虎、长桥、华泰/中信/东方财富 A 股等
> - **场外基金/理财**：像支付宝/蚂蚁财富、天天基金、且慢、雪球基金、银行理财/积存金
> - **现金与银行卡**：常用储蓄卡、微信/支付宝零钱
> - **房产或负债（可选）**：如果有房贷、消费贷想一起算家庭净资产也可以加上

用户口述完后，一次性帮他注册所有账户（注意区分 `kind`、`owner`、`currencies` 与 `accounting_mode`）：
```bash
fin account add <id> --name "<名称>" --owner <member_id> --kind <brokerage|fund_platform|wealth|bank|wallet|property|liability> --currencies <CNY,USD,HKD> --aliases "<口语简称>"
fin onboard complete accounts
```
> 提示：同一券商如果夫妻各有账户，直接建两个独立账户 ID（如 `futu_self`、`futu_partner`），系统天然隔离绝不串账。

---

### Step 3 · 冷启动资产录入 (`initial_assets`) — 多模态「有什么发什么」

**引导话术：**
> 太好了，账户架子已经搭好！现在开始填真实数字，**完全不用手工抄表，也先不用翻几年前的历史账单**，你手头有什么直接丢给我就行：
> - 📱 **持仓很多一屏截不完**：直接打开券商/基金 App，**缓慢往下滑录一段 10 秒手机录屏**发给我，我会抽帧去重提取！
> - 🖼️ **资产总览 / 银行余额 / 基金持仓页**：直接发**截图**；
> - 📄 **有现成的券商月结单 PDF / 交割单 CSV / 导出表格**：直接把文件发给我（有历史出入金就能直接解锁 XIRR 和宽基对比！）；
> - 💬 **手头暂时不方便截的卡**：直接**口述大概余额**，我会标成「口述待核」先算进总盘子，以后有空再核销。

**Agent 提取与 Staging 铁律：**
1. 把识别到的资产组装为标准 Staging JSON：
   - **存量证券持仓与期初现金**：优先写入 **`opening_balances`**（保留 `date`、`quantity`、可选 `unit_cost`/`total_cost`、以及建账日 `opening_value`；成本看不清就留空，绝不填 0！）；
   - **银行卡/零钱余额、房产/房贷**：写入 **`asset_snapshots`**（按真实证据标 `verified_screenshot` 或 `provisional_manual`）；
   - **场外基金、理财、积存金**：写入 **`wealth_holdings`**（有份额/克数和代码用 `unit_quote`，纯余额理财用 `manual_value`）；
   - **同时附上 `expected_account_totals`**（截图上看到的账户总资产数字），让引擎做确定性算术核验！
2. 创建并预览暂存批次：
   ```bash
   fin stage create <<'EOF'
   { ... }
   EOF
   ```
3. **把预览表清晰展示给用户确认**：列出账户、明细笔数、合计金额、以及引擎报出的任何 `ARITHMETIC_MISMATCH`（单位/漏行偏差）、`DUPLICATE_SUSPECT` 或 `PRE_OPENING_OVERLAP` 告警。
4. 用户说“没问题/确认”后原子入账（如果录错了随时可 `fin stage undo <batch_id>` 一键回滚）：
   ```bash
   fin stage commit <batch_id> --build
   fin onboard complete initial_assets
   ```

---

### Step 4 · 点亮首版全景看板 & 首份六维体检 (`first_dashboard`)

执行行情刷新、看板编译与首次体检：
```bash
fin refresh-market
fin build
fin check
fin diagnose
fin onboard complete first_dashboard
```
（若开启了飞书镜像/主后端，顺手执行 `fin feishu push` 上传在线 HTML 看板！）

**交付话术要点：**
- 第一时间给出看板路径（`reports/dashboard.html` 或飞书在线看板提示），让用户马上看到视觉正反馈；
- 用 3–5 句通俗人话讲清楚 `fin diagnose` 的**首份体检发现**（例如：当前净资产、大类分布、有没有隐性单票集中度偏高、现金安全垫够不够）；
- 清晰说明当前处于 **`Tier 1/2/3/4`** 哪一层，以及“接下来只要多补哪一项（比如历史出入金流水）就能解锁 XIRR 和宽基超额对比”。

---

### Step 5 · 投资基准与风险偏好 (`preferences`，可跳过)

**引导话术：**
> 看板已经跑起来了！接下来可以花 1 分钟定一下你的“体检标尺”（以后随时能改，也可以先跳过）：
> 1. **你想拿自己的投资收益跟哪几个宽基比？** 默认是标普 500 (`SPY`)、纳指 100 (`QQQ`)、沪深 300 (`CSI300`)，还可以加全球股票 (`VT`)、恒生指数 (`HSI`)、恒生科技 (`HSTECH`)；
> 2. **风控红线**：单只股票占金融资产超过多少希望我提醒你（默认 `25%`）？家里想留几个月应急现金安全垫（默认 `6` 个月）？
> 3. **（可选）** 你有没有想设定的目标大类资产配比（比如现金/宽基/个股比例），或者需要防跟自己所在行业/雇主高度同源的资产？

**落地命令：**
```bash
fin config set-benchmarks <SPY QQQ CSI300 ...>
fin config set-profile --single-stock-max-pct <25> --target-cash-buffer-months <6> [--target-allocation '{...}'] [--employer "<行业或公司>" --correlation-guard "<说明>"]
fin onboard complete preferences
# 或用户说先用默认/跳过：fin onboard skip preferences
```

---

### Step 6 · 巡检机制定制 & 跨 Agent 接入收口 (`patrol_and_connect`，可跳过)

1. 引导用户设定自己的监控目标与巡检周期（详细访谈见 [references/patrol-interview.md](patrol-interview.md)）；
2. 根据 Step 1 选定的后端，调用 `fin connect-card --target <doubao|claude|codex|t3|generic>` 生成 **「第二 Agent 接入卡」**（详细模板见 [references/connect-cards.md](references/connect-cards.md)）；
3. 核验完成并庆祝上线：
   ```bash
   fin onboard complete patrol_and_connect --patrol <weekly|monthly|daily|annual|off> --connect-via <doubao|claude|codex|t3|generic>
   fin onboard status
   ```
   （如开启了私有 Git 同步，执行一次 `fin remote push` 把初始化状态安全落库！）
