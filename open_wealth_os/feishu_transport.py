"""Feishu transports. Never echo subprocess output, request URLs or credentials."""
import csv
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from uuid import uuid4

from .storage import FinanceError


def checked(value):
    if (not isinstance(value, dict) or value.get("ok") is False or value.get("code", 0) != 0
            or value.get("error")):
        raise FinanceError("飞书请求失败，请检查权限和配置")
    return value["data"] if isinstance(value.get("data"), dict) else value


def run_cli(root, *args):
    exe = shutil.which("lark-cli")
    if not exe:
        raise FinanceError("未安装 lark-cli，请安装并登录或配置 OpenAPI")
    try:
        proc = subprocess.run([exe, *args], cwd=root, capture_output=True, text=True,
                              stdin=subprocess.DEVNULL, timeout=90)
        if proc.returncode:
            raise FinanceError("lark-cli 调用失败，请核对登录状态、权限及表结构")
        return checked(json.loads(proc.stdout))
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError):
        raise FinanceError("lark-cli 不可用或响应无效") from None


def logged_in(root):
    try:
        data = run_cli(root, "auth", "status", "--json", "--verify")
        user = data.get("identities", {}).get("user", {})
        return (data.get("verified") is not False and user.get("tokenStatus") not in ("expired", "invalid")
                and (user.get("status") in ("active", "valid", "authenticated", "logged_in", "ready", "ok")
                     or user.get("tokenStatus") == "valid" or data.get("logged_in") is True
                     or (data.get("identity") == "user" and data.get("verified") is True)))
    except FinanceError:
        return False


class LarkCLI:
    def __init__(self, root, cfg):
        self.root, self.cfg = root, cfg

    def call(self, *args):
        return run_cli(self.root, *args, "--as", "user")

    def resolve(self, url):
        data = self.call("base", "+url-resolve", "--url", url)
        return data.get("base_token") or data.get("app_token")

    def import_csv(self, name, header, rows):
        with tempfile.TemporaryDirectory(dir=self.root / "state") as folder:
            path = Path(folder) / (name + ".csv")
            with path.open("w", encoding="utf-8-sig", newline="") as out:
                writer = csv.DictWriter(out, fieldnames=header)
                writer.writeheader()
                writer.writerows(rows)
            args = ["drive", "+import", "--type", "bitable", "--file", str(path.relative_to(self.root)),
                    "--name", name]
            if self.cfg.get("folder_token"):
                args += ["--folder-token", self.cfg["folder_token"]]
            data = self.call(*args)
        return data.get("token") or data.get("base_token"), data.get("table_id")

    def tables(self):
        data = self.call("base", "+table-list", "--base-token", self.cfg["base_token"])
        return {t["name"]: t.get("table_id") or t.get("id") for t in data["tables"]}

    def create(self, name, header):
        fields = [dict(name=k, type="text") for k in header]
        data = self.call("base", "+table-create", "--base-token", self.cfg["base_token"],
                         "--name", name, "--fields", json.dumps(fields))
        table = data.get("table", data)
        return table.get("table_id") or table.get("id")

    def table_args(self, table):
        return ["--base-token", self.cfg["base_token"], "--table-id", table]

    def records(self, table):
        offset, revision, header, result = 0, None, None, []
        while True:
            page = self.call("base", "+record-list", *self.table_args(table), "--format", "json",
                             "--limit", "200", "--offset", str(offset))
            if offset and (revision != page.get("rev") or header != page.get("fields")):
                raise FinanceError("远程表在分页期间发生变化")
            revision, header = page.get("rev"), page.get("fields")
            if "record_id_list" in page:
                records = [dict(record_id=rid, fields=dict(zip(header, cells, strict=True)))
                           for rid, cells in zip(page["record_id_list"], page["data"], strict=True)]
            else:
                records = page.get("items", page.get("records"))
            if not isinstance(records, list):
                raise FinanceError("远程记录格式无效")
            result.extend(records)
            if not page.get("has_more"):
                return header, result
            next_offset = page.get("next_offset", offset + len(records))
            if next_offset <= offset or not records or len(result) > 20000:
                raise FinanceError("分页异常或 ROW_LIMIT_EXCEEDED")
            offset = next_offset

    def write(self, table, changes):
        # One sequential write at a time. Keep financial data out of process arguments.
        with tempfile.TemporaryDirectory(dir=self.root / "state") as folder:
            path = Path(folder) / "row.json"
            for index, row in enumerate(changes):
                if index:
                    time.sleep(0.21)
                path.write_text(json.dumps(row["fields"], ensure_ascii=False))
                args = ["base", "+record-upsert", *self.table_args(table),
                        "--json", "@" + str(path.relative_to(self.root))]
                if row.get("record_id"):
                    args.extend(["--record-id", row["record_id"]])
                self.call(*args)

    def upload(self, path):
        args = ["drive", "+upload", "--file", str(path.relative_to(self.root))]
        if self.cfg.get("dashboard_file_token"):
            args.extend(["--file-token", self.cfg["dashboard_file_token"]])
        elif self.cfg.get("folder_token"):
            args.extend(["--folder-token", self.cfg["folder_token"]])
        return self.call(*args).get("file_token")


class OpenAPI:
    ORIGIN = "https://open.feishu.cn/open-apis/"

    def __init__(self, root, cfg):
        self.cfg, self.token = cfg, None

    def request(self, path, payload=None, content_type="application/json", auth=True):
        headers = {"Content-Type": content_type}
        if auth:
            if not self.token:
                app, secret = os.getenv("FEISHU_APP_ID"), os.getenv("FEISHU_APP_SECRET")
                if not app or not secret:
                    raise FinanceError("缺少 FEISHU_APP_ID 或 FEISHU_APP_SECRET")
                res = self.request("auth/v3/tenant_access_token/internal", dict(app_id=app, app_secret=secret), auth=False)
                self.token = res.get("tenant_access_token")
                if not self.token:
                    raise FinanceError("飞书鉴权失败")
            headers["Authorization"] = "Bearer " + self.token
        data = json.dumps(payload).encode() if isinstance(payload, dict) else payload
        req = urllib.request.Request(self.ORIGIN + path, data, headers)
        for attempt in range(4):
            try:
                with urllib.request.urlopen(req, timeout=45) as res:
                    return checked(json.load(res))
            except urllib.error.HTTPError as exc:
                if exc.code != 429 or attempt == 3:
                    raise FinanceError(f"飞书 HTTP {exc.code}") from None
                delay = exc.headers.get("x-ogw-ratelimit-reset", exc.headers.get("Retry-After", ""))
                time.sleep(min(120, int(delay)) if delay.isdigit() else 2 ** attempt)
            except (OSError, json.JSONDecodeError):
                raise FinanceError("飞书网络错误或响应无效") from None

    def endpoint(self, table=None):
        path = "bitable/v1/apps/" + self.cfg["base_token"] + "/tables"
        return path + "/" + table if table else path

    def items(self, path, limit=500):
        seen, out, token = set(), [], ""
        while True:
            query = {"page_size": limit}
            if token:
                query["page_token"] = token
            data = self.request(path + "?" + urllib.parse.urlencode(query))
            out.extend(data["items"])
            if not data.get("has_more"):
                return out
            token = data.get("page_token")
            if not token or token in seen or len(out) > 20000:
                raise FinanceError("分页异常或 ROW_LIMIT_EXCEEDED")
            seen.add(token)

    def tables(self):
        return {t["name"]: t["table_id"] for t in self.items(self.endpoint(), 100)}

    def create(self, name, header):
        fields = [dict(field_name=k, type=1) for k in header]
        return self.request(self.endpoint(), dict(table=dict(name=name, fields=fields)))["table_id"]

    def records(self, table):
        path = self.endpoint(table)
        header = [f["field_name"] for f in self.items(path + "/fields", 100)]
        return header, self.items(path + "/records")

    def write(self, table, changes):
        for update, op in ((False, "batch_create"), (True, "batch_update")):
            rows = [r for r in changes if bool(r.get("record_id")) == update]
            for start in range(0, len(rows), 500):
                self.request(self.endpoint(table) + "/records/" + op, dict(records=rows[start:start + 500]))

    def upload(self, path):
        boundary = uuid4().hex
        content = path.read_bytes()
        fields = dict(file_name=path.name, parent_type="explorer",
                      parent_node=self.cfg.get("folder_token", ""), size=str(len(content)))
        if self.cfg.get("dashboard_file_token"):
            fields["file_token"] = self.cfg["dashboard_file_token"]
        parts = [f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
                 for k, v in fields.items()]
        parts += [f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="dashboard.html"\r\n'
                  'Content-Type: text/html\r\n\r\n'.encode(), content, f"\r\n--{boundary}--\r\n".encode()]
        return self.request("drive/v1/files/upload_all", b"".join(parts),
                            "multipart/form-data; boundary=" + boundary)["file_token"]
