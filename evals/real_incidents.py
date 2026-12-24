"""Start or check a folder of real incidents. See README.md for the columns.

  python real_incidents.py new real
  python real_incidents.py check real
"""
import csv
import io
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).parent
FILES = dict(causes="cause,fix,cost,share_percent,works_percent,hours_to_start,hours_min,hours_max",
             settings="setting,value,meaning",
             incidents="date,symptoms,ruled_out,true_cause,first_fix,first_fix_worked,final_fix,budget,notes")
# Lowest value, highest value, and whether the services need a whole number.
MONEY, HOURS = (0, 10_000_000, True), (.01, 1000)
LIMITS = dict(value_if_fixed=MONEY, loss=MONEY, hours_until_loss=HOURS, horizon_hours=HOURS, default_budget=MONEY)
# The network needs a prior and a strength. These turn a share of incidents into a modest prior.
STRENGTH, TOTAL = .8, .3


def table(folder, name, problems):
    path = folder / f"{name}.csv"
    if not path.exists():
        problems.append(f"{path.name} is missing")
        return []
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1252", errors="replace")  # Excel's plain CSV format
    first = text.split("\n", 1)[0]
    rows = list(csv.reader(io.StringIO(text, newline=""), delimiter=";" if first.count(";") > first.count(",") else ","))
    header = [h.strip().lower() for h in rows[0]] if rows else []
    if missing := [c for c in FILES[name].split(",") if c not in header]:
        problems.append(f"{path.name} is missing the column {', '.join(missing)}")
        return []
    out = []
    for number, row in enumerate(rows[1:], 2):
        if any(cell.strip() for cell in row):
            if len(row) > len(header):
                problems.append(f"{path.name} row {number}: too many columns. Put quotes around text that has commas")
                continue
            cells = dict.fromkeys(header, "") | {h: " ".join(v.split()) for h, v in zip(header, row)}
            out.append((f"{path.name} row {number}", cells))
    return out


def load(folder):
    """Return (data, problems, warnings). Data has the same layout as incidents.json."""
    folder, problems, warnings = Path(folder), [], []

    def number(where, row, column, low, high, whole=False):
        try:
            value = float(row[column].replace("$", "").replace("%", "").replace(",", ""))
            if low <= value <= high and (not whole or value == int(value)):
                return int(value) if whole else value
        except ValueError:
            pass
        kind = "whole number" if whole else "number"
        problems.append(f"{where}: {row.get('setting') or column} must be a {kind} from {low} to {high}, not {row[column]!r}")
        return low

    values = {row["setting"].lower(): (where, row) for where, row in table(folder, "settings", problems)}
    setting = {}
    for name in LIMITS:
        if name in values:
            setting[name] = number(*values[name], "value", *LIMITS[name])
        else:
            problems.append(f"settings.csv has no {name}")

    estimates, names, fixes = {}, {}, {}
    for where, row in table(folder, "causes", problems):
        cause, fix = row["cause"], row["fix"]
        if not cause or not fix or cause.lower() in (*names, "unknown") or fix.lower() in fixes:
            problems.append(f"{where}: give every cause and fix its own name, other than unknown")
            continue
        names[cause.lower()], fixes[fix.lower()] = cause, fix
        low = number(where, row, "hours_min", *HOURS)
        high = number(where, row, "hours_max", *HOURS)
        if high < low:
            problems.append(f"{where}: hours_max is less than hours_min")
        estimates[cause] = dict(share=number(where, row, "share_percent", .1, 100), strength=STRENGTH, action=fix,
                                cost=number(where, row, "cost", *MONEY), duration=[low, high],
                                delay=number(where, row, "hours_to_start", 0, 1000),
                                effectiveness=number(where, row, "works_percent", 1, 99) / 100)
    if not 2 <= len(estimates) <= 8:
        problems.append(f"causes.csv needs 2 to 8 valid causes, not {len(estimates)}")
    total = sum(e["share"] for e in estimates.values())
    if estimates and abs(total - 100) > 5:
        warnings.append(f"share_percent adds up to {total:g}, so it was scaled to 100")
    for e in estimates.values():
        e["prior"] = round(e.pop("share") / total * TOTAL / STRENGTH, 6)

    def known(where, text, options, column):
        if text.lower() in options:
            return options[text.lower()]
        problems.append(f"{where}: {column} {text!r} is not in causes.csv")

    incidents, skipped = [], 0
    for where, row in table(folder, "incidents", problems):
        if not row["symptoms"]:
            problems.append(f"{where}: describe the symptoms")
        out = [known(where, c.strip(), names, "ruled_out") for c in row["ruled_out"].split(";") if c.strip()]
        first, final = [known(where, row[c], fixes, c) if row[c] else None for c in ("first_fix", "final_fix")]
        worked = {"yes": True, "no": False, "": None, "unknown": None}.get(row["first_fix_worked"].lower(), "bad")
        if worked == "bad":
            problems.append(f"{where}: first_fix_worked must be yes, no or unknown")
        if worked is not None and not row["first_fix"]:
            problems.append(f"{where}: first_fix_worked needs a first_fix")
        budget = number(where, row, "budget", *MONEY) if row["budget"] else setting.get("default_budget", 0)
        if not row["true_cause"] or row["true_cause"].lower() == "unknown":
            skipped += 1
            continue
        cause = known(where, row["true_cause"], names, "true_cause")
        if cause is None:
            continue
        if cause in out:
            problems.append(f"{where}: {cause} is both ruled out and the true cause")
        if cause.lower() in row["symptoms"].lower():
            warnings.append(f"{where}: the symptoms name the true cause. Was that known at the start?")
        right = estimates[cause]["action"]
        if worked is True and first and first != right:
            warnings.append(f"{where}: {first!r} worked, but the fix listed for {cause} is {right!r}")
        # Only a fix aimed at the true cause says anything about whether that fix works.
        works = True if final == right else worked if first == right else None
        incidents.append(dict(id=len(incidents) + 1, report=[row["symptoms"]], ruled_out=sorted({c for c in out if c}),
                              budget=budget, first_fix=first, truth=dict(cause=cause, fix_works=works)))
    if not incidents:
        problems.append("incidents.csv has no incident with a known cause yet")
    data = dict(note=f"Real incidents from {folder.name}", real=True, skipped=skipped, leak=.02,
                value_if_fixed=setting.get("value_if_fixed"), loss=setting.get("loss"),
                mean_time_to_loss=setting.get("hours_until_loss"), horizon=setting.get("horizon_hours"),
                estimates=estimates, incidents=incidents)
    return data, problems, warnings


def new(folder):
    folder = Path(folder)
    if folder.exists():
        raise SystemExit(f"{folder} already exists, so nothing was changed")
    folder.mkdir(parents=True)
    for name in ("causes", "settings"):
        shutil.copy(HERE / "template" / f"{name}.csv", folder)
    (folder / "incidents.csv").write_text(FILES["incidents"] + "\n", encoding="utf-8")
    print(f"Created {folder}. Replace the example causes, check the settings, then add incidents.")


def check(folder):
    data, problems, warnings = load(folder)
    for line in problems:
        print("Fix:", line)
    for line in warnings:
        print("Check:", line)
    rows = data["incidents"]
    print(f"{len(rows)} incidents ready to score, {data['skipped']} with an unknown cause, {len(problems)} problems")
    if rows and not problems:
        print(f"\n{'':<32}{'your estimate':>14}{'recorded':>10}")
        total = sum(e["prior"] for e in data["estimates"].values())
        for cause, e in data["estimates"].items():
            print(f"{cause:<32}{e['prior'] / total:>14.0%}{sum(r['truth']['cause'] == cause for r in rows) / len(rows):>10.0%}")
        if len(rows) < 20:
            print("\nWith fewer than 20 incidents, treat any result as a rough hint.")
    return not problems


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] not in ("new", "check"):
        raise SystemExit(__doc__)
    if sys.argv[1] == "new":
        new(sys.argv[2])
    elif not check(sys.argv[2]):
        raise SystemExit(1)
