# Open WealthOS

面向个人和家庭的本地财务账本，支持 macOS、Linux 和 Python 3.10 以上版本。核心命令、HTML 生成和测试仅依赖标准库。PDF 导入按需加载 PyMuPDF。Git 同步需要系统 Git，默认关闭。

## 创建独立工作区

在项目根目录执行以下命令。模板含配置文件和 CSV 表头，没有账户、持仓或交易。

```sh
export WEALTH_OS_HOME="$(mktemp -d)"
cp -R templates/workspace/. "$WEALTH_OS_HOME/"
python3 -B scripts/fin.py status
python3 -B scripts/fin.py build
```

长期使用时请把模板复制到持久目录。运行 `scripts/install_cli.sh` 可将 `fin` 链接到 `~/.local/bin`，也可以通过 `pyproject.toml` 安装命令。工作区按以下顺序定位。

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
