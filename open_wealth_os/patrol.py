"""Deterministic local-time schedules and durable per-rule notification receipts."""
import argparse
from calendar import monthrange
from datetime import date, datetime, time, timedelta
from hashlib import sha256
import json
import re

from . import notify
from .patrol_rules import MODULES, domains, evaluate
from .storage import FinanceError, atomic_write, decimal, iso_date
from .workspace import TEMPLATE, split, write_json

CADENCES = ("daily", "weekly", "monthly", "annual")
STATE = "patrol_state.json"
DEFAULTS = json.loads((TEMPLATE / "config/patrol.json").read_text())


def validate(cfg):
    try:
        for name, choices in (("enabled_domains", MODULES), ("channels", notify.CHANNELS)):
            values = cfg[name]
            if (not isinstance(values, list) or len(set(values)) != len(values)
                    or not set(values) <= set(choices) or (name == "channels" and not values)):
                raise ValueError
        if set(cfg["rules"]) != set(DEFAULTS["rules"]) or set(cfg["schedules"]) != set(CADENCES):
            raise ValueError
        for key, value in cfg["rules"].items():
            if key == "policy_renewal_advance_days":
                if not isinstance(value, list) or any(type(v) is not int or v < 0 for v in value):
                    raise ValueError
            elif type(value) not in (int, float) or decimal(value) < 0:
                raise ValueError
        for name, s in cfg["schedules"].items():
            if set(s) != set(DEFAULTS["schedules"][name]) or type(s["enabled"]) is not bool:
                raise ValueError
            times = s["times"] if name == "daily" else [s["time"]]
            if not isinstance(times, list) or not times or any(
                    not re.fullmatch(r"([01][0-9]|2[0-3]):[0-5][0-9]", t) for t in times):
                raise ValueError
            for key, high in (("weekday", 7), ("day_of_month", 31), ("day", 31), ("month", 12)):
                if key in s and (type(s[key]) is not int or not 1 <= s[key] <= high):
                    raise ValueError
        for name, values in cfg["review_prompts"].items():
            if name not in CADENCES or not isinstance(values, list) or not all(isinstance(v, str) for v in values):
                raise ValueError
    except (KeyError, TypeError, ValueError, AttributeError):
        raise FinanceError("巡检配置无效，请核对域、渠道、数值、日期和 HH:MM 时间") from None
    return cfg


def configuration(store):
    raw = store.config("patrol")
    cfg = json.loads(json.dumps(DEFAULTS))
    try:
        for key, value in raw.items():
            if key == "schedules":
                for name, item in value.items():
                    cfg[key][name].update(item)
            elif key in ("rules", "review_prompts"):
                cfg[key].update(value)
            elif key in ("frequency", "connect_via", "channels", "enabled_domains"):
                cfg[key] = value
        if "schedules" not in raw and "frequency" in raw:
            for name, item in cfg["schedules"].items():
                item["enabled"] = raw["frequency"] == name
    except (KeyError, TypeError, AttributeError, ValueError):
        raise FinanceError("巡检配置格式无效") from None
    return validate(cfg)


def configure(store, cfg, args):
    for field in ("enabled_domains", "channels"):
        if getattr(args, field) is not None:
            cfg[field] = split(getattr(args, field))
    for key in cfg["rules"]:
        value = getattr(args, key)
        if value is not None:
            cfg["rules"][key] = [int(v) for v in split(value)] if isinstance(value, list) else value
    for name, item in cfg["schedules"].items():
        for key in item:
            value = getattr(args, name + "_" + key)
            if value is not None:
                item[key] = sorted(set(split(value))) if key == "times" else value
    for name in args.clear_prompts:
        for k in CADENCES if name == "all" else [name]:
            cfg["review_prompts"][k] = []
    for name, question in args.add_prompt:
        cfg["review_prompts"].setdefault(name, []).append(question)
    write_json(store.root / "config/patrol.json", validate(cfg))
    return cfg


def clock(through=None):
    return datetime.combine(through, time(23, 59, 59)) if through else datetime.now().replace(microsecond=0)


def period(name, day):
    return day.strftime({"daily": "%Y-%m-%d", "weekly": "%G-W%V", "monthly": "%Y-%m", "annual": "%Y"}[name])


def slots(name, s, day):
    if name == "daily":
        return [datetime.combine(day, time.fromisoformat(t)) for t in sorted(set(s["times"]))]
    if name == "weekly":
        day += timedelta(days=s["weekday"] - day.isoweekday())
    else:
        month = s.get("month", day.month)
        day = day.replace(month=month, day=min(s.get("day", s.get("day_of_month")), monthrange(day.year, month)[1]))
    return [datetime.combine(day, time.fromisoformat(s["time"]))]


def next_slot(name, s, now):
    day = now.date()
    for stamp in slots(name, s, day):
        if stamp > now:
            return stamp.isoformat()
    if name == "monthly":
        day = day.replace(day=monthrange(day.year, day.month)[1]) + timedelta(days=1)
    elif name == "annual":
        day = date(day.year + 1, 1, 1)
    else:
        day += timedelta(days=1 if name == "daily" else 7)
    return slots(name, s, day)[0].isoformat()


def read_state(store):
    path = store.state / STATE
    wid = sha256(str(store.root.resolve()).encode()).hexdigest()[:16]
    data = json.loads(path.read_text()) if path.exists() else {}
    if data.get("workspace_id") != wid:
        return dict(workspace_id=wid, periods={}, acknowledged={})
    return data


def pending(entry, channels):
    return any("pending_delivery" in entry.get("receipts", {}).get(c, {}).values() for c in channels)


def due(cfg, state, now):
    jobs = {}
    for name, sched in cfg["schedules"].items():
        if not sched["enabled"]:
            continue
        key = period(name, now.date())
        for p, entry in state["periods"].get(name, {}).items():
            if p <= key and (entry.get("status") == "pending_delivery" or pending(entry, cfg["channels"])):
                jobs[name, p] = None
        entry = state["periods"].get(name, {}).get(key, {})
        for slot in slots(name, sched, now.date()):
            if name != "daily" and entry.get("status") == "delivered":
                break
            if slot <= now and entry.get("last_run", "") < slot.isoformat():
                jobs[name, key] = slot.isoformat()
    return jobs


def overdue(store, today):
    cfg, state = configuration(store), read_state(store)
    if cfg == DEFAULTS and not state["periods"]:
        from .onboarding import evidence
        if (not any(row["date"] <= str(today) for row in store.read("expenses"))
                and not evidence(store, str(today))):
            return []
    now = clock(None if today == date.today() else today)
    return [f"{name} {p}" for name, p in due(cfg, state, now) if name != "daily"]


def report(name, key, day, cfg, evaluated):
    signals, common, by_period = evaluated
    summary = common | by_period.get(name, {})
    return dict(cadence=name, period_key=key, through=str(day), signals=signals, summary=summary,
                review_prompts=cfg["review_prompts"].get(name, []))


def markdown(r):
    lines = [f'# {r["cadence"]} 巡检 · {r["period_key"]}', '', f'截至 {r["through"]}', '']
    lines.extend(f"- {label} {value}" for label, value in r["summary"].items())
    lines += ["", "## 触发信号", ""]
    lines.extend([f'- {sig["detail"]}' for sig in r["signals"]] or ["无触发信号"])
    if r["review_prompts"]:
        lines += ["", "## 复盘问题", ""] + ["- " + q for q in r["review_prompts"]]
    return "\n".join(lines) + "\n"


def execute(store, cfg, state, now, cadence, preview=False, no_notify=False):
    day = now.date()
    jobs = due(cfg, state, now) if cadence == "due" else {
        (n, period(n, day)): now.isoformat() for n in CADENCES if cadence in ("all", n)}
    results, evaluated = [], None
    for (name, key), slot in jobs.items():
        entries = state["periods"].setdefault(name, {})
        entry = entries.setdefault(key, dict(receipts={}))
        path = store.root / "reports/patrol" / f"{name}_{key}.md"

        def save(status):
            entry["status"] = status
            write_json(store.state / STATE, state)

        if slot:
            if not preview:
                save("due")
            if evaluated is None:
                evaluated = evaluate(store, cfg, day)
            r = report(name, key, day, cfg, evaluated)
            if preview:
                results.append(r)
                continue
            # Retain undelivered morning signals if the next daily slot has different findings.
            retained = {s["rule_key"]: s for s in entry.get("report", {}).get("signals", [])
                        if any(m.get(s["rule_key"]) == "pending_delivery" for m in entry["receipts"].values())}
            retained.update({s["rule_key"]: s for s in r["signals"]})
            r["signals"] = list(retained.values())
            entry["report"] = r
            save("evaluated")
        else:
            r = entry["report"]
            if preview:
                results.append(r)
                continue
        atomic_write(path, markdown(r))
        keys = [s["rule_key"] for s in r["signals"]]
        if name != "daily":
            keys.append("digest")
        channels = cfg["channels"]
        for channel in channels:
            receipts = entry["receipts"].setdefault(channel, {})
            for rule in keys:
                receipts.setdefault(rule, "pending_delivery")
        if slot:
            entry["last_run"] = now.isoformat()
        if pending(entry, channels):
            save("pending_delivery")
        errors = {}
        if not no_notify:
            for channel in channels:
                receipts = entry["receipts"][channel]
                waiting = {k for k, v in receipts.items() if v == "pending_delivery"}
                if not waiting:
                    continue
                subset = r
                if channel != "local":
                    subset = r | {"signals": [s for s in r["signals"] if s["rule_key"] in waiting]}
                outcome = notify.deliver(store, channel, f"Open WealthOS · {name} {key}", markdown(subset), path)
                if outcome["sent"]:
                    receipts.update(dict.fromkeys(waiting, "delivered"))
                    entry.setdefault("last_delivery", {})[channel] = now.isoformat()
                    write_json(store.state / STATE, state)
                else:
                    errors[channel] = outcome["error"]
        external = [c for c in channels if c != "local"]
        delivered = all(any(entry["receipts"][c].get(k) == "delivered" for c in external or channels) for k in keys)
        save(("delivered" if delivered else "pending_delivery") if keys else "evaluated")
        results.append(r | dict(status=entry["status"], report=str(path), errors=errors,
                                receipts=entry["receipts"]))
    return {"reports": results}


def dispatch(store, args):
    cfg, op = configuration(store), args.operation
    if op == "configure":
        return configure(store, cfg, args)
    if op == "test-notify":
        path = store.root / "reports/patrol/test.md"
        channels = [args.channel] if args.channel else cfg["channels"]
        return {c: notify.deliver(store, c, "Open WealthOS", "巡检通知测试", path) for c in channels}
    now, state = clock(getattr(args, "through", None)), read_state(store)
    if op == "show":
        schedules = {}
        for name, s in cfg["schedules"].items():
            history = state["periods"].get(name, {})
            latest = max(history.values(), key=lambda r: r.get("last_run", ""), default={})
            schedules[name] = dict(next_due=next_slot(name, s, now) if s["enabled"] else None,
                                   **{k: latest.get(k) for k in ("status", "last_run", "last_delivery", "receipts")})
        return dict(config=cfg, active_domains=domains(store, cfg), schedules=schedules,
                    due=list(due(cfg, state, now)), acknowledged=state["acknowledged"])
    if op == "ack":
        items = [(n, p) for n, history in state["periods"].items() if args.cadence in ("all", n)
                 for p in history if p == (args.period or max(history))]
        if not items:
            raise FinanceError("未找到指定周期的巡检记录")
        for name, key in items:
            state["acknowledged"].setdefault(name, {})[key] = now.isoformat()
        write_json(store.state / STATE, state)
        return {"acknowledged": items}
    return execute(store, cfg, state, now, args.cadence, op == "preview" or args.dry_run,
                   getattr(args, "no_notify", False))


def register(sub):
    sub.add_parser("show")
    p = sub.add_parser("configure")
    p.add_argument("--enabled-domains", "--domains", nargs="*")
    p.add_argument("--channels", nargs="+")
    for key, default in DEFAULTS["rules"].items():
        options = dict(nargs="+") if isinstance(default, list) else dict(type=float)
        p.add_argument("--" + key.replace("_", "-"), **options)
    for name, schedule in DEFAULTS["schedules"].items():
        for key, value in schedule.items():
            flag = "--" + name + "-" + key.replace("_", "-")
            if key == "enabled":
                p.add_argument(flag, "--" + name, action=argparse.BooleanOptionalAction)
            elif key == "times":
                p.add_argument(flag, nargs="+")
            else:
                p.add_argument(flag, type=type(value))
    p.add_argument("--add-prompt", "--add-review-prompt", nargs=2, action="append", default=[], metavar=("CADENCE", "TEXT"))
    p.add_argument("--clear-prompts", "--clear-review-prompts", action="append", choices=("all", *CADENCES), default=[])
    for op in ("preview", "run", "ack"):
        p = sub.add_parser(op)
        default = "due" if op == "run" else "all"
        p.add_argument("--cadence", choices=(default, *CADENCES), default=default)
        if op == "ack":
            p.add_argument("--period")
        else:
            p.add_argument("--through", type=iso_date)
        if op == "run":
            p.add_argument("--due", dest="cadence", action="store_const", const="due")
            p.add_argument("--dry-run", action="store_true")
            p.add_argument("--no-notify", action="store_true")
    sub.add_parser("test-notify").add_argument("--channel", choices=notify.CHANNELS)
