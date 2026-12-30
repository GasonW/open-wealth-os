# Open WealthOS · 跨 Agent 接入卡（Connect Card）指南

Open WealthOS 的一大核心体验是 **「一份账本，任意 Agent 随处共写」**——比如在电脑的 T3 Code / Claude Code / Codex 里做深度复盘，平时在外面用手机豆包（云主机）随手记一笔消费或丢张持仓截图，两边数据自动同步不打架。

引导结束（或用户随时说“我想在手机豆包/另一台电脑上也连进来”）时，先执行：
```bash
fin connect-card --target <doubao|claude|codex|t3|generic>
```
再结合用户当前的持久化后端，整理成下面**复制即用**的接入卡交付给用户。

> ⚠️ **安全红线**：接入卡中**绝不写入任何 PAT Token、SSH 私钥或飞书 App Secret**！只给安全的仓库地址/空间提示，引导用户在目标 Agent 里通过安全方式完成授权登录。未确认提交的暂存草稿（`state/staging/`）与无痕试算数据永不同步到远端或飞书空间。

---

## 场景 A：私有 Git 主后端（推荐：电脑 + 手机豆包 / 多端协作）

交付给用户的复制模板（发给手机豆包或其他新 Agent 即可）：

> **📱 在手机豆包 / 新 Agent 接入我的 Open WealthOS 账本**
>
> 请帮我在这台环境里接入我的个人 Open WealthOS 财务账本，按下面 3 步做：
> 1. **安装引擎与技能**：
>    ```bash
>    git clone https://github.com/GasonW/open-wealth-os.git ~/.local/share/open-wealth-os
>    ~/.local/share/open-wealth-os/scripts/install_cli.sh
>    ~/.local/share/open-wealth-os/scripts/install_skill.sh
>    export PATH="$HOME/.local/bin:$PATH"
>    ```
> 2. **拉取我的私有数据工作区**（如需要 Git 授权，请向我安全索要私有仓凭据，切勿打印或写入仓库）：
>    ```bash
>    fin remote connect-git --url <PRIVATE_DATA_REPO_URL> --dir ~/WealthData --set-default
>    ```
> 3. **日常协作规范**：
>    - 每次记账/录快照前先跑 `fin remote pull` 获取电脑端最新账本；
>    - 写完后默认自动重建 `家庭财务看板.html`，跑 `fin remote push` 推回私有仓（若要在手机看看板，顺手跑 `fin home publish --to feishu` 或 `--to icloud`）；
>    - 先跑一次 `fin status --card` 向我汇报当前家庭状态卡与版本信息吧！（引擎默认自动检查升级，也可随时用 `fin version` / `fin upgrade` 核对版本一致）

---

## 场景 B：飞书个人空间主后端（`lark-cli`，适合纯手机豆包 / 不想碰 Git）

交付给用户的复制模板：

> **🪶 在新 Agent 通过飞书接入我的 Open WealthOS 账本**
>
> 请帮我接入存放在个人飞书空间里的 Open WealthOS 账本：
> 1. **安装 Open WealthOS 引擎与飞书官方 `lark-cli`**：
>    ```bash
>    git clone https://github.com/GasonW/open-wealth-os.git ~/.local/share/open-wealth-os
>    ~/.local/share/open-wealth-os/scripts/install_cli.sh
>    ~/.local/share/open-wealth-os/scripts/install_skill.sh
>    export PATH="$HOME/.local/bin:$PATH"
>    npm install -g @larksuite/cli@latest
>    ```
> 2. **登录我的个人飞书账号**（请引导我完成浏览器 OAuth 授权，确认是个人空间而非公司空间）：
>    ```bash
>    lark-cli auth login --recommend
>    ```
> 3. **初始化瞬时工作区并绑定我的个人多维表格**（我等下把个人多维表格链接发给你）：
>    ```bash
>    fin init ~/WealthData --set-default
>    fin feishu bind --mode primary --base-url "<个人飞书多维表格链接>" --space-type personal
>    fin feishu pull && fin build && fin status
>    ```
> 4. **日常协作规范**：
>    - 每次操作前先 `fin feishu pull` 拉取最新核心业务表；
>    - 改完后执行 `fin build && fin feishu push` 同步回个人飞书，并原地更新飞书云盘里的在线 HTML 看板（我在手机飞书收藏的链接不用换！）。

---

## 场景 C：私有 Git 主后端 + 飞书只读投影（黄金组合）

向用户一句话说明分工，避免误操作：
- **写账本一律走 Git**（`fin remote pull` → 写入 → `fin build && fin remote push`），保证无限行数与完整版本回滚；
- **看台账与手机看板走飞书 / iCloud**：执行 `fin home publish --to feishu`（原地覆盖飞书云盘 HTML，收藏链接不变）或 `fin home publish --to icloud`（iPhone「文件」App 直开），**不需要装 Obsidian**；如果用户习惯用 Obsidian，也可按需在 `fin init --obsidian <路径>` 中开启同步。
