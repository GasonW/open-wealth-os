# Open WealthOS

面向个人和家庭的本地财务账本，支持 macOS、Linux 和 Python 3.10 以上版本。核心命令、HTML 生成和测试仅依赖标准库。PDF 导入按需加载 PyMuPDF。Git 同步需要系统 Git，默认关闭。

## 创建独立工作区

项目根目录可用 `python3 -B scripts/fin.py` 代替下文的 `fin`。安装命令可用 `scripts/install_cli.sh` 或通过 `pyproject.toml` 安装。只对空目录执行初始化，数据保存在发行仓库外。

```sh
fin init ~/wealth-demo --demo
fin --workspace ~/wealth-demo diagnose
fin init ~/wealth-data --set-default
fin workspace current
fin workspace use ~/wealth-data
fin onboard status
```

演示数据全部合成，初始化直接生成 `reports/dashboard.html`。不带 `--demo` 时仅包含模板、空表和上手进度。工作区按以下顺序定位。

1. 命令行 `--workspace DIR`。
2. 环境变量 `WEALTH_OS_HOME`。
3. 当前目录及上级目录中最近的 `.wealth-os.json` 所在目录。
4. `~/.config/open-wealth-os/current` 中保存的路径或目录链接。
5. 当前仓库中同时存在 `config/` 和 `ledger/` 的目录。

工作区内同名 JSON 配置优先于旧版 YAML 后缀文件。旧版文件仍需符合 JSON 语法。首版以人民币汇总。配置、账本、报表和笔记应保存在发行仓库外。

## 账户与成员

在工作区的 `config/accounts.json` 中按 ID 登记账户。以下为合成示例。

```json
{
  "demo": {
    "name": "样本账户",
    "owner": "self",
    "kind": "brokerage",
    "accounting_mode": "full_ledger",
    "currencies": ["CNY"],
    "aliases": ["样本"],
    "statement_provider": "",
    "broker_account_no": "",
    "freshness_days": 45,
    "include_in_networth": true,
    "include_in_portfolio": true,
    "default_expense_for": [],
    "securities_only_snapshots": {},
    "mmf_labels": {}
  }
}
```

`owner` 引用 `config/household.json` 中的成员 ID。快照的 `owner` 可以单独覆盖归属。单成员看板隐藏切换栏。账户类型支持 `brokerage`、`fund_platform`、`wealth`、`bank`、`wallet`、`property`、`liability`、`household` 和 `other`。核算模式分别为完整流水、快照加净申赎、仅快照，对应 `full_ledger`、`snapshot_plus_flows` 和 `snapshot_only`。

```sh
fin snapshot add --account demo --type account_net --amount 10000 --status verified_screenshot
fin audit
fin freshness
fin performance
fin networth-weekly
fin build
```

本地看板位于工作区的 `reports/dashboard.html` 和 `vault/01_财务看板/财务看板.html`。默认启用净资产和投资模块。按需启用收支、保险及计划。投前强门禁仅在 `rigor_level` 为 `strict` 或填写了 `system_gate_start_date` 时生效。

## 期初、估值与收益

- `ledger/opening_balances.csv` 支持 `holding`、`cash`、`mmf` 和 `account_nav`。同一账户的期初明细使用同一天。被 `superseded_by` 替代的行失效。最早有效日期为 T0，成交和流水只计日期严格晚于 T0 的增量。
- 持仓可填 `total_cost` 或 `unit_cost`，成本未知时留空。整户期初净值优先使用 `account_nav.opening_value`，否则合计有效明细的期初市值。收益计算在内存中建立起始现金流。账本保留原始交易历史。
- 仅有快照、期初之后没有活动、观测不足 30 天或缺少必要数据时，收益汇总返回 `insufficient_data` 和原因。按账本估算时标记 `estimated`，其余可算收益标记 `complete`。基准支持 SPY、QQQ、CSI300、VT、HSI 和 HSTECH。
- `ledger/wealth_holdings.csv` 的 `unit_quote` 按份额或克数估值，`snapshot_bridged` 依据快照后对应产品的净申赎调整，`manual_value` 使用填报市值。金额以行内币种计。穿透比例用 `lookthrough_json` 存放类别与小数比例的 JSON 对象。
- 事务持有工作区文件锁。首次写表前将原始 CSV 和状态持久化至 `state/`。下次打开时回滚未提交事务，已提交事务只清理备份。

## 可选集成

- 传入存在的 `--vault DIR`，或明确设置 `obsidian_root` 后，才启用外部笔记双向同步。后者可通过 `WEALTH_OS_VAULT` 覆盖。空白工作区忽略继承的外部目录。首次接入请先用副本验证同步。
- `git_sync.enabled` 控制 Git 同步。仅当 `auto_push` 同时开启时，写入才会自动推送。只对私有工作区配置远端。
- `fin reconcile FILE --account ID` 支持 PDF、交易 CSV 和电子对账单 XLSX。按 `statement_provider` 选择 futu、cmb 或 zhangle。若同一来源有多个账户，按 `broker_account_no` 路由，匹配不唯一时显式指定。文件和月结单按账户隔离，订单号在账户内去重。PDF 密码可由 `WEALTH_OS_PDF_PASSWORD` 提供。
- `fin workflow statements --no-mail` 读取工作区 `raw/statements/` 中的本地 PDF。可选邮箱在家庭配置的 `mailboxes` 下按名称登记 `host`、`account`、`folder` 和 `sender`，通过 `WEALTH_OS_IMAP_PASSWORD` 提供凭据。通知读取 `WEALTH_OS_SMTP_HOST`、`WEALTH_OS_SMTP_USER`、`WEALTH_OS_SMTP_PASSWORD` 和 `WEALTH_OS_RECIPIENTS`。请勿将密码写入工作区或提交到 Git。

## 旧版迁移与验收

```sh
python3 -B scripts/migrate_legacy_workspace.py OLD_DIR NEW_DIR --mapping PRIVATE_MAPPING
scripts/check_release.sh
scripts/check_release.sh --source OLD_DIR --through YYYY-MM-DD --mapping PRIVATE_MAPPING
```

迁移只复制财务配置和账本到全新目录，默认关闭外部桥接和 Git 推送。迁移映射可包含 `members` 数组、按账户 ID 索引的 `accounts` 覆盖项，以及将快照 ID 映射到成员 ID 的 `snapshot_owners`。旧产品配置会迁入 CSV。

不带参数的发行检查执行 PII 门禁和合成测试。提供旧仓库后另行执行黄金回归。回归仅从受信任且 Git 状态干净的旧仓复制引擎、账本与配置到临时目录，双方使用同一截止日和本地行情，结束后检查原仓状态。未提供映射时，回归脚本从旧版成员视图导出临时归属表。输出只含比较范围、数量与差额。扫描器检查文件名和正文，使用摘要匹配已知敏感词，并检查邮箱、私人目录和常见凭据格式。新来源仍需审查未在规则内的个人信息。

## Agent 上手与偏好

```sh
fin member list
fin member add partner --name 成员乙 --role partner --insured
fin member update self --insured
fin account add bank --name 样本银行 --kind bank --owner self --default-expense-for CNY
fin account add broker --kind brokerage --currencies CNY,HKD,USD --aliases 样本证券
fin account update broker --freshness-days 35 --include-in-portfolio --no-include-in-networth
fin account list
fin asset add --market 港股 --code 01234 --name 样本股
fin asset list
fin config set-modules networth portfolio expenses insurance
fin config set-benchmarks CSI300 VT
fin config set-profile --storage-backend local --rigor-level standard --target-cash-buffer-months 6 --single-stock-max-pct 20 --target-allocation '{"现金货币":0.3,"宽基指数":0.5,"个股权益":0.2}'
fin config show
fin onboard complete profile_and_sync
```

账户与成员 ID 可以用位置参数或 `--id`。保险使用登记的成员 ID。账户完整参数见 `fin account add --help`。列表用逗号或空格分隔。宽基和启用模块按整组替换。目标资产配置用合计为 1 的比例，单股上限用百分数。现金月数与配置比例写入 `cashflow_policy.json`，其余家庭偏好写入 `household.json`。雇主与相关性说明分别用 `--employer` 和 `--correlation-guard`。可设置 `--storage-backend local|git|feishu` 和 `--view-adapters feishu_mirror,obsidian`。后端偏好与实际授权分开配置。通过下文的 fin feishu bind 绑定个人飞书空间。

`fin onboard status` 同步本机 `state/onboarding.json` 和 `vault/00_上手引导_Checklist.md`。成员、模块或后端变更后需重新确认。账户、有效资产、首版看板及无阻断体检按实际数据自动核验。可执行 `fin onboard complete accounts` 等命令主动核验，未满足条件时返回 blocked。仅最后两步可跳过。

```sh
fin onboard complete preferences
fin onboard complete patrol_and_connect --patrol weekly --connect-via codex
fin onboard status
fin build
```

可用 `fin onboard skip preferences`、`fin onboard skip patrol_and_connect`。巡检频率与接入方式保存在 `config/patrol.json`，不会安装系统定时任务。`fin onboard reset` 清除本机确认与跳过记录，保留账本并重新核验。新工作区构建时展示未完成进度，未启用引导的历史工作区保持原样。

## 从提取结果安全入账

Agent 将截图、录屏、表格、结单或口述提取为 JSON。用 `fin stage create --file batch.json` 或从标准输入传入。原始材料留在本机。以下示例依赖上文登记的银行账户。

```json
{
  "asset_snapshots": [
    {"date":"2026-01-01","account_id":"bank","type":"cash","amount":"1234.50","currency":"CNY","verification_status":"verified_screenshot","source":"screen-1"}
  ],
  "expected_account_totals": [
    {"account_id":"bank","currency":"CNY","total_nav":"1234.50"}
  ]
}
```

- 顶层可混合 `opening_balances`、`asset_snapshots`、`wealth_holdings`、`trades`、`cashflows`、`expenses` 和 `insurance_policies` 数组，字段名见同名 CSV 表头。金额用原币单位，证券代码用字符串保留前导零。缺失 ID 自动生成，未给出的核验状态默认为 `provisional_manual`。
- 校验总额按账户和币种分别汇总同一时点的持仓、现金、货基和产品。整户净值与明细分别核验，明细和总额相加会造成重复计算。绝对偏差超过 0.01 原币单位报 `ARITHMETIC_MISMATCH`。仅给整户总额时只能核对该数字。
- `fin stage list` 查看批次。用 `fin stage preview ID` 复核标准化记录和告警，确认后执行 `fin stage commit ID --build`。提交会重新检查。重复与期初重叠默认阻断，可分别用 `--skip-duplicates`、`--skip-pre-opening` 排除，格式错误和总额不符无法跳过。
- `fin stage discard ID` 丢弃待处理记录。提交前原表与 SHA-256 保存在 `state/batches/`，`fin stage undo ID` 仅在受影响表指纹一致时原子恢复，之后执行 `fin build` 更新报表。撤销能力留在提交设备。生成看板或推送失败时检查批次状态，已提交的批次请勿重复入账。

## 六维诊断与协作

`fin diagnose [--through YYYY-MM-DD]` 离线返回流动性、配置与集中度、同现金流基准、选股与择时、摩擦与反事实、数据健康与保险。缺失结果使用 null，并解释原因和补录路径。Tier 1 为初始或仅快照阶段，Tier 2 有期初、产品或交易明细，Tier 3 能求解组合 XIRR，Tier 4 还具有成交、基准超额和择时归因。实际解锁能力见 `unlocked` 与 `locked`。

现金覆盖按前三个自然月有记录且汇率齐备的月份估算。单票、证券市场与报价币种按金融资产计算权重。年化时间加权收益用年度 Modified Dietz 连乘估算，组合含基金时使用全期 Modified Dietz 估算。择时差与盈亏贡献针对股票组合。费率达到 0.5% 的成交计入高摩擦统计。未覆盖完整建仓历史时不显示误导性的回放金额。

仅使用已确认私有的空数据仓库，Git 协议无法核实托管平台的公开权限。使用 SSH 或 Git 凭据管理器，禁止在 URL 或配置中嵌入密码或令牌。

```sh
fin remote init-git --url "$PRIVATE_REPO" --branch main
fin remote status
fin remote push
fin connect-card --target doubao
# 第二台设备
fin remote connect-git --url "$PRIVATE_REPO" --dir ~/wealth-data --set-default
fin remote pull
fin check
```

默认手动同步，`init-git --auto-push` 开启写后同步。支持自选分支，远端有多个分支时接入可传 `--branch`。写前先拉取，合并冲突会中止变基并保留本地提交。追踪的原件、凭据、本机状态和符号链接会阻断同步。接入卡支持 doubao、claude、codex、t3、generic，本机路径或含凭据地址仅显示占位符。只在可信设备接入，私有 Git 仍会保存明文财务数据和提交历史。


## 多周期巡检

新工作区从 [默认巡检配置](templates/workspace/config/patrol.json) 启用日、周、月、年四个周期，默认只在本地生成报告。旧版上手设置中的单一频率仍生效。使用 `fin onboard complete patrol_and_connect --patrol weekly` 会切换到仅每周运行，`off` 关闭全部周期。多周期设置用下面的命令。

```sh
fin patrol show
fin patrol configure --daily --daily-times 09:30,16:35 --weekly --weekly-weekday 1 --weekly-time 09:00
fin patrol configure --monthly --monthly-day-of-month 2 --annual --annual-month 1 --annual-day 3
fin patrol configure --single-stock-max-pct 20 --policy-renewal-advance-days 30,14 --min-cash-buffer-months 6
fin patrol configure --clear-prompts weekly --add-prompt weekly "本周净资产变化的主要原因是什么？"
fin patrol preview --cadence all --through 2026-12-23
fin patrol run --cadence due --dry-run
fin patrol run --due
fin patrol run --cadence weekly --no-notify
fin patrol ack --cadence weekly --period 2026-W52
```

- `--enabled-domains` 整组替换域，`--no-daily` 等开关只关对应周期。巡检按家庭模块过滤。单股按已完整估值的证券市值占比计算，剔除宽基标的。回撤相对本地历史报价峰值，日变动比较当天与前一个报价日。配置偏离按百分点计算。收支从本周期首日累计至截止日，缺汇率单列。
- 调度使用机器本地时间，周一为 1，月末不存在的日期取当月最后一天。显式 `--through` 按该日结束计算。`--due` 补跑当前已到期的周期，并重试此前未投递报告。指定周期可以提前运行。预览和试运行不写文件、不发送、不确认。静态复盘问题仅附在报告中，运行时不调用模型，不刷新行情，不改账本。
- 报告写入 `reports/patrol/<cadence>_<period>.md`。日报无信号时只记录求值，不发送。每个工作区的 `state/patrol_state.json` 按周期、期间、规则和渠道记回执。纯本地模式以落盘为准。配置外部渠道后，至少一个外部渠道成功才算送达，失败的渠道单独重试。`--no-notify` 会留下待投递记录，后续计划任务可发送。`ack` 单独记已读，不能替代投递回执。`status` 与 `check` 只显示周月年待办，保持原账本健康判定。

### 通知与调度

将以下结构放入工作区私有的 `config/integrations.local.json`。此文件由工作区 Git 忽略。不要把机器人地址、口令或令牌放在巡检配置、命令历史或共享仓库里。后台进程也需能读取引用的环境变量。通知可能包含私人财务数据，请先核对收件人。

```json
{
  "webhook": {"provider": "auto", "url_env": "WEALTH_OS_WEBHOOK_URL"},
  "smtp": {"host_env": "WEALTH_OS_SMTP_HOST", "user_env": "WEALTH_OS_SMTP_USER", "password_env": "WEALTH_OS_SMTP_PASSWORD", "recipients_env": "WEALTH_OS_RECIPIENTS", "port": 465}
}
```

Webhook 用 HTTPS。可显式选择 `feishu`、`wecom`、`bark`、`telegram` 或 `generic`，Telegram 另设 `chat_id_env`，地址指向 sendMessage。SMTP 使用 SSL，收件人用逗号分隔。用 `fin patrol configure --channels local,macos_notification,webhook,smtp` 选择通道。`fin patrol test-notify --channel webhook` 会实际发送测试消息，不消费业务状态。

```sh
fin schedule install --dry-run
fin schedule install
fin schedule status
fin schedule uninstall --dry-run
fin schedule uninstall
```

安装器每分钟唤起一次到期检查，按工作区绝对路径区分 LaunchAgent 或 crontab 标记块。移动工作区前先卸载旧任务。macOS 的桌面、下载、文稿及 iCloud 目录可能受 TCC 限制，建议将数据目录放在 `~/WealthData`。预演不会调用系统调度服务。

## 飞书个人空间

仅在个人空间使用，严禁将私人资产同步至公司组织空间。优先使用 [官方 lark-cli](https://github.com/larksuite/cli) 并执行 `lark-cli auth login`。同步调用使用 `--as user`。运行以下示例前先在本机设置个人空间的链接和目录变量。

```sh
fin feishu doctor
fin feishu bind --mode mirror --base-url "$BASE_URL" --folder-token "$FOLDER_TOKEN" --space-type personal
fin feishu push --tables accounts,expenses --dry-run
fin build
fin feishu push
fin feishu push --dashboard-only
fin connect-card --target doubao
```

- 默认将模式、空间、Base、表映射和看板标识保存在本机集成文件的 `feishu` 对象中。仅在明确愿意共享这些标识的私有工作区使用 `--shared-config` 写入 `config/feishu.json`。已有本机配置优先。`--table expenses=TABLE_ID` 可重复指定，未映射时按同名表发现。仅绑定目录且尚无 Base 时，首次推送用 CLI 导入首张 CSV 创建 Base。已有 Base 缺表时自动创建文本列。看板首次上传保存文件标识，后续覆盖同一文件。
- 白名单包括 accounts、opening_balances、asset_snapshots、wealth_holdings、trades、cashflows、fund_cashflows、expenses、insurance_policies 和 pending_reconciliations。accounts 使用 id 和 metadata_json，其余表沿用 CSV 表头。使用文本列保留证券代码前导零和十进制精度。推送按业务 id 新增或更新，保留仅远端存在的记录。全量推送前检查合并后的行数。单表达到 1500 行预警，超过 2000 行阻断。确有更高配额时可用 `--feishu-plan pro` 将保护线调整至 20000 行。
- 镜像模式以本地或 Git 为准。飞书主后端使用 `fin feishu bind --mode primary`，写前执行 `fin feishu pull`，写后执行 `fin build` 和 `fin feishu push`。拉取会在同一事务内替换所选表，请先保存本地未同步内容。空表覆盖非空本地数据需显式指定 `--allow-empty`。同步的 `--dry-run` 只列本地范围、行数和传输方式，不联网验证远端内容。家庭成员、资产配置、行情、基准、公司事件与原始附件不随业务表传输。
- 可选 `--transport openapi`，用环境变量 `FEISHU_APP_ID` 和 `FEISHU_APP_SECRET` 访问已向应用授权的 Base。缺少 CLI 且两项环境变量齐全时也会走该路径。OpenAPI 使用 Base 直链或 `--base-token`，每批最多 500 行，遇到 429 有限退避。诊断与接入卡不输出个人表格令牌。
