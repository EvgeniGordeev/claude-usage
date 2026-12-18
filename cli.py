#!/usr/bin/env python3
"""
cli.py - Command-line interface for Claude Code and Codex usage.

Commands:
  scan      - Scan JSONL files and update the database
  today     - Print today's usage summary
  stats     - Print all-time usage statistics
  dashboard - Scan + open browser + start dashboard server
"""

import os
import sys
import sqlite3
from pathlib import Path
from datetime import datetime, date, timedelta

from scanner import LONG_CONTEXT_SQL, VERSION, local_timestamp_sql
from pricing import (  # noqa: F401 (re-exported for callers and tests)
    CACHE_WRITE_1H_MULTIPLIER, OPENAI_PRICING, PRICING, calc_cost, get_pricing,
)

DB_PATH = Path(os.environ.get("CLAUDE_USAGE_DB", Path.home() / ".claude" / "usage.db"))


def fmt(n):
    if n >= 1_000_000:
        return f"{n/1_000_000:.2f}M"
    if n >= 1_000:
        return f"{n/1_000:.1f}K"
    return str(n)

def fmt_cost(c):
    return f"${c:.4f}"

def hr(char="-", width=60):
    print(char * width)

def require_db():
    if not DB_PATH.exists():
        print("Database not found. Run: python cli.py scan")
        sys.exit(1)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    # Ensure the schema is current before querying. The read commands query the
    # `agents` table and the `is_subagent`/`agent_id` columns, so a pre-existing
    # DB from before those were added would raise "no such column" when a read
    # command runs before the next scan migrates it. init_db is idempotent
    # (CREATE ... IF NOT EXISTS + additive column checks), so this is a cheap
    # no-op once migrated. Mirrors get_dashboard_data in dashboard.py.
    from scanner import init_db
    init_db(conn)
    return conn


def usage_breakdown(conn, start=None, end=None):
    """Return display totals by model and day, pricing each request tier first."""
    local_day = local_timestamp_sql("timestamp")
    where = "WHERE day BETWEEN ? AND ?" if start is not None else ""
    rows = conn.execute(f"""
        SELECT {local_day} AS day, COALESCE(NULLIF(model, ''), 'unknown') AS model_name,
               source, {LONG_CONTEXT_SQL} AS long_context,
               SUM(input_tokens) AS inp, SUM(output_tokens) AS out,
               SUM(cache_read_tokens) AS cr, SUM(cache_creation_tokens) AS cc,
               SUM(cache_creation_1h_tokens) AS cc1h, COUNT(*) AS turns
        FROM turns
        {where}
        GROUP BY day, model_name, source, long_context
    """, (start, end) if where else ())
    by_model = {}
    by_day = {}
    fields = ("inp", "out", "cr", "cc", "turns")
    for r in rows:
        key = (r["model_name"], r["source"])
        model = by_model.setdefault(key, dict.fromkeys((*fields, "cost"), 0))
        day = by_day.setdefault(r["day"], dict.fromkeys((*fields, "cost"), 0))
        cost = calc_cost(key[0], r["inp"] or 0, r["out"] or 0, r["cr"] or 0,
                         r["cc"] or 0, r["cc1h"] or 0, long_context=r["long_context"], source=key[1])
        for field in fields:
            model[field] += r[field] or 0
            day[field] += r[field] or 0
        model["cost"] += cost
        day["cost"] += cost
    models = sorted(by_model, key=lambda key: (-by_model[key]["inp"] - by_model[key]["out"], key))
    return [(key, by_model[key]) for key in models], by_day


def model_cost(model, source, cost):
    return "n/a" if source == "codex" and not get_pricing(model, source=source) else fmt_cost(cost)


# ── Commands ──────────────────────────────────────────────────────────────────

def cmd_scan(projects_dir=None):
    from scanner import scan
    scan(projects_dir=Path(projects_dir) if projects_dir else None)


def cmd_today():
    conn = require_db()
    today = date.today().isoformat()

    local_day = local_timestamp_sql("timestamp")
    rows, _ = usage_breakdown(conn, today, today)

    sessions = conn.execute(f"""
        SELECT COUNT(*) AS cnt FROM (
            SELECT DISTINCT session_id, source FROM turns WHERE {local_day} = ?
        )
    """, (today,)).fetchone()

    subagent = conn.execute(f"""
        SELECT
            COUNT(*) as turns,
            SUM(input_tokens + output_tokens + cache_read_tokens + cache_creation_tokens) as tokens
        FROM turns
        WHERE {local_day} = ?
          AND COALESCE(is_subagent, 0) = 1
    """, (today,)).fetchone()

    print()
    hr()
    print(f"  Today's Usage  ({today})")
    hr()

    if not rows:
        print("  No usage recorded today.")
        print()
        conn.close()
        return

    total_inp = total_out = total_cr = total_cc = total_turns = 0
    total_cost = 0.0

    for (model, source), r in rows:
        total_cost += r["cost"]
        total_inp += r["inp"] or 0
        total_out += r["out"] or 0
        total_cr  += r["cr"]  or 0
        total_cc  += r["cc"]  or 0
        total_turns += r["turns"]
        print(f"  {model:<30}  turns={r['turns']:<4}  in={fmt(r['inp']):<8}  "
              f"out={fmt(r['out']):<8}  cost={model_cost(model, source, r['cost'])}")

    hr()
    print(f"  {'TOTAL':<30}  turns={total_turns:<4}  in={fmt(total_inp):<8}  out={fmt(total_out):<8}  cost={fmt_cost(total_cost)}")
    print()
    print(f"  Sessions today:   {sessions['cnt']}")
    print(f"  Subagent tokens:  {fmt(subagent['tokens'] or 0)}  ({fmt(subagent['turns'] or 0)} turns)")
    print(f"  Cache read:       {fmt(total_cr)}")
    print(f"  Cache creation:   {fmt(total_cc)}")
    hr()
    print()
    conn.close()


def cmd_week():
    conn = require_db()

    today_d = date.today()
    start_d = today_d - timedelta(days=6)
    start = start_d.isoformat()
    end = today_d.isoformat()

    local_day = local_timestamp_sql("timestamp")
    by_model, per_day = usage_breakdown(conn, start, end)

    sessions = conn.execute(f"""
        SELECT COUNT(*) AS cnt FROM (
            SELECT DISTINCT session_id, source FROM turns
            WHERE {local_day} BETWEEN ? AND ?
        )
    """, (start, end)).fetchone()

    print()
    hr()
    print(f"  Weekly Usage  ({start} to {end})")
    hr()

    if not by_model:
        print("  No usage recorded in the last 7 days.")
        print()
        conn.close()
        return

    print("  By Day:")
    for i in range(7):
        d = (start_d + timedelta(days=i)).isoformat()
        b = per_day.get(d, {"turns": 0, "inp": 0, "out": 0, "cost": 0.0})
        print(f"    {d}  turns={b['turns']:<4}  in={fmt(b['inp']):<8}  out={fmt(b['out']):<8}  cost={fmt_cost(b['cost'])}")

    hr()
    print("  By Model:")

    total_inp = total_out = total_cr = total_cc = total_turns = 0
    total_cost = 0.0
    for (model, source), r in by_model:
        total_cost  += r["cost"]
        total_inp   += r["inp"] or 0
        total_out   += r["out"] or 0
        total_cr    += r["cr"]  or 0
        total_cc    += r["cc"]  or 0
        total_turns += r["turns"]
        print(f"    {model:<30}  turns={r['turns']:<4}  in={fmt(r['inp']):<8}  "
              f"out={fmt(r['out']):<8}  cost={model_cost(model, source, r['cost'])}")

    hr()
    print(f"    {'TOTAL':<30}  turns={total_turns:<4}  in={fmt(total_inp):<8}  out={fmt(total_out):<8}  cost={fmt_cost(total_cost)}")
    print()
    print(f"  Sessions this week:  {sessions['cnt']}")
    print(f"  Cache read:          {fmt(total_cr)}")
    print(f"  Cache creation:      {fmt(total_cc)}")
    hr()
    print()
    conn.close()


def cmd_stats():
    conn = require_db()

    # Session-level info (count, date range)
    session_info = conn.execute(f"""
        SELECT
            COUNT(*)                  as sessions,
            {local_timestamp_sql("MIN(first_timestamp)")} as first_day,
            {local_timestamp_sql("MAX(last_timestamp)")} as last_day
        FROM sessions
    """).fetchone()

    # All-time totals from turns (more accurate — per-turn model attribution)
    totals = conn.execute("""
        SELECT
            SUM(input_tokens)             as inp,
            SUM(output_tokens)            as out,
            SUM(cache_read_tokens)        as cr,
            SUM(cache_creation_tokens)    as cc,
            SUM(cache_creation_1h_tokens) as cc1h,
            COUNT(*)                      as turns
        FROM turns
    """).fetchone()

    # By model from turns (each turn has the actual model used)
    by_model, _ = usage_breakdown(conn)
    model_sessions = {(r["model_name"], r["source"]): r["sessions"] for r in conn.execute("""
        SELECT COALESCE(NULLIF(model, ''), 'unknown') AS model_name, source,
               COUNT(DISTINCT session_id) AS sessions
        FROM turns GROUP BY model_name, source
    """)}

    # Top 5 projects from turns (join with sessions for project name)
    top_projects = conn.execute("""
        SELECT project_name, SUM(inp) AS inp, SUM(out) AS out,
               SUM(turns) AS turns, COUNT(session_id) AS sessions
        FROM (
            SELECT COALESCE(s.project_name, 'unknown') AS project_name, t.session_id,
                   SUM(t.input_tokens) AS inp, SUM(t.output_tokens) AS out, COUNT(*) AS turns
            FROM turns t
            LEFT JOIN sessions s ON t.session_id = s.session_id AND t.source = s.source
            GROUP BY project_name, t.session_id, t.source
        )
        GROUP BY project_name
        ORDER BY inp + out DESC
        LIMIT 5
    """).fetchall()

    # Subagent totals (subagent tokens are included in the all-time totals above)
    subagent = conn.execute("""
        SELECT
            COUNT(*) as turns,
            SUM(input_tokens + output_tokens + cache_read_tokens + cache_creation_tokens) as tokens
        FROM turns
        WHERE COALESCE(is_subagent, 0) = 1
    """).fetchone()

    # Match the dashboard's 30 local calendar days ending today.
    today = date.today()
    start = today - timedelta(days=29)
    daily_avg = conn.execute(f"""
        SELECT
            AVG(daily_inp) as avg_inp,
            AVG(daily_out) as avg_out
        FROM (
            SELECT
                {local_timestamp_sql("timestamp")} as day,
                SUM(input_tokens) as daily_inp,
                SUM(output_tokens) as daily_out
            FROM turns
            WHERE day BETWEEN ? AND ?
            GROUP BY day
        )
    """, (start.isoformat(), today.isoformat())).fetchone()

    # Build total cost across all models
    total_cost = sum(r["cost"] for _, r in by_model)

    print()
    hr("=")
    tool_name = "claude-usage" if any(source == "codex" for (_, source), _ in by_model) else "Claude Code Usage"
    print(f"  {tool_name} - All-Time Statistics")
    hr("=")

    first_date = session_info["first_day"] or ""
    last_date = session_info["last_day"] or ""
    print(f"  Period:           {first_date} to {last_date}")
    print(f"  Total sessions:   {session_info['sessions'] or 0:,}")
    print(f"  Total turns:      {fmt(totals['turns'] or 0)}")
    print(f"  Subagent turns:   {fmt(subagent['turns'] or 0)}")
    print()
    print(f"  Input tokens:     {fmt(totals['inp'] or 0):<12}  (uncached prompt tokens)")
    print(f"  Output tokens:    {fmt(totals['out'] or 0):<12}  (generated tokens)")
    print(f"  Cache read:       {fmt(totals['cr'] or 0)}")
    print(f"  Cache creation:   {fmt(totals['cc'] or 0)}")
    print(f"  Subagent tokens:  {fmt(subagent['tokens'] or 0):<12}  (included in totals)")
    print()
    print(f"  Est. total cost:  ${total_cost:.4f}")
    hr()

    print("  By Model:")
    for (model, source), r in by_model:
        print(f"    {model:<30}  sessions={model_sessions[(model, source)]:<4}  turns={fmt(r['turns']):<6}  "
              f"in={fmt(r['inp']):<8}  out={fmt(r['out']):<8}  cost={model_cost(model, source, r['cost'])}")

    hr()
    print("  Top Projects:")
    for r in top_projects:
        print(f"    {(r['project_name'] or 'unknown'):<40}  sessions={r['sessions']:<3}  "
              f"turns={fmt(r['turns'] or 0):<6}  tokens={fmt((r['inp'] or 0)+(r['out'] or 0))}")

    if daily_avg["avg_inp"]:
        hr()
        print("  Daily Average (last 30 days):")
        print(f"    Input:   {fmt(int(daily_avg['avg_inp'] or 0))}")
        print(f"    Output:  {fmt(int(daily_avg['avg_out'] or 0))}")

    hr("=")
    print()
    conn.close()


def cmd_dashboard(projects_dir=None, host=None, port=None, no_browser=False, surface=None):
    import threading

    from dashboard import RESCAN_LOCK, running_dashboard_url, serve

    host = host or os.environ.get("HOST", "localhost")
    port = int(port or os.environ.get("PORT", "8080"))

    # A dashboard already serving this address: report where instead of
    # crashing on "Address already in use" (and skip a redundant scan).
    existing = running_dashboard_url(host, port)
    if existing:
        print(f"Dashboard already running at {existing}")
        return

    # Something else owns the port: say so plainly instead of a traceback, and
    # before the background scan starts.
    import errno
    import socket

    try:
        socket.create_server((host, port)).close()
    except OSError as e:
        if e.errno == errno.EADDRINUSE:
            sys.exit(f"Port {port} on {host} is in use by another program.\n"
                     f"  Find it:  claude-usage port {port}\n"
                     f"  Or pick another port:  claude-usage dashboard --port {port + 1}")
        raise

    # Keep the startup scan in a background thread so the server can bind and
    # serve without waiting for a large ~/.claude/projects backlog, which can
    # take well over a minute. The VS Code extension can verify the dashboard
    # page as soon as the server binds. Usage fills in as the scan commits.
    #
    # Capture cmd_scan into a local so the background thread closes over the
    # current binding — keeps the test suite's mock.patch(cli.cmd_scan) effective
    # and prevents the thread from ever touching the real DB after a patch lifts.
    scan = cmd_scan

    def background_scan():
        with RESCAN_LOCK:
            print("Scanning in the background...")
            scan(projects_dir=projects_dir)
            print("Background scan complete.")

    threading.Thread(target=background_scan, daemon=True).start()

    # Open a browser for users running this as a script (see README). The VS Code
    # extension passes --no-browser since it embeds the dashboard in a webview.
    on_ready = None
    if not no_browser:
        import webbrowser

        def on_ready(url):
            threading.Thread(target=webbrowser.open, args=(url,), daemon=True).start()

    serve(host=host, port=port, surface=surface,
          projects_dirs=[projects_dir] if projects_dir else None, on_ready=on_ready)


def port_listeners(port):
    """Return [(pid, name)] for processes listening on TCP ``port``.

    Uses ``lsof`` on macOS/Linux and ``netstat`` + ``tasklist`` on Windows.
    Returns None when the needed tool is unavailable.
    """
    import subprocess

    def run(*cmd):
        try:
            return subprocess.run(cmd, capture_output=True, text=True, timeout=10).stdout
        except (OSError, subprocess.SubprocessError):
            return None

    found = []
    if os.name == "nt":
        out = run("netstat", "-ano", "-p", "TCP")
        if out is None:
            return None
        for line in out.splitlines():
            parts = line.split()
            if len(parts) >= 5 and parts[3] == "LISTENING" and parts[1].endswith(f":{port}"):
                pid = parts[4]
                name = ""
                listing = run("tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH") or ""
                if listing.startswith('"'):
                    name = listing.split('"')[1]
                found.append((int(pid), name))
        return found
    out = run("lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-Fpc")
    if out is None:
        return None
    pid = None
    for line in out.splitlines():
        if line.startswith("p") and line[1:].isdigit():
            pid = int(line[1:])
        elif line.startswith("c") and pid is not None:
            found.append((pid, line[1:]))
            pid = None
    return found


def cmd_port(port=None):
    """Show which program is listening on a port (default: the dashboard's)."""
    import subprocess

    from dashboard import running_dashboard_url

    port = int(port or os.environ.get("PORT", "8080"))
    listeners = port_listeners(port)
    if listeners is None:
        sys.exit("Cannot look up the port: `lsof` (macOS/Linux) or `netstat` (Windows) was not found.")
    if not listeners:
        print(f"Nothing is listening on port {port}.")
        sys.exit(1)

    seen = set()
    for pid, name in listeners:
        if pid in seen:
            continue
        seen.add(pid)
        print(f"Port {port} is used by {name or 'unknown'} (pid {pid})")
        if os.name != "nt":
            try:
                cmdline = subprocess.run(["ps", "-o", "command=", "-p", str(pid)],
                                         capture_output=True, text=True, timeout=10).stdout.strip()
            except (OSError, subprocess.SubprocessError):
                cmdline = ""
            if cmdline:
                print(f"  command: {cmdline}")
        if name.lower().startswith(("com.docker", "docker")):
            try:
                containers = subprocess.run(
                    ["docker", "ps", "--filter", f"publish={port}", "--format", "{{.Names}} ({{.Image}})"],
                    capture_output=True, text=True, timeout=10).stdout.split("\n")
            except (OSError, subprocess.SubprocessError):
                containers = []
            for container in filter(None, containers):
                print(f"  docker container: {container}")
    url = running_dashboard_url("localhost", port)
    if url:
        print(f"  This is a claude-usage dashboard: {url}")


# ── Entry point ───────────────────────────────────────────────────────────────

USAGE = """
claude-usage — Claude Code and Codex

Usage:
  python cli.py scan [--projects-dir PATH]   Scan JSONL files and update database
  python cli.py today                        Show today's usage summary
  python cli.py week                         Show last 7 days (per-day + by-model)
  python cli.py stats                        Show all-time statistics
  python cli.py dashboard [--projects-dir PATH] [--host HOST] [--port PORT] [--no-browser] [--surface SURFACE]
                                                 Scan + start dashboard (opens a browser unless --no-browser)
  python cli.py port [PORT]                  Show which program is listening on a port (default 8080)
  python cli.py --version                    Print the version and exit
"""

COMMANDS = {
    "scan": cmd_scan,
    "today": cmd_today,
    "week": cmd_week,
    "stats": cmd_stats,
    "dashboard": cmd_dashboard,
    "port": cmd_port,
}

def parse_named_arg(args, flag):
    """Extract a --flag VALUE pair from an argument list."""
    for i, arg in enumerate(args):
        if arg == flag and i + 1 < len(args):
            return args[i + 1]
    return None

def main():
    """Console entry point (``claude-usage``) and ``python cli.py`` dispatch."""
    if len(sys.argv) >= 2 and sys.argv[1] in ("--version", "-V", "version"):
        print(VERSION)
        sys.exit(0)

    if len(sys.argv) < 2 or sys.argv[1] not in COMMANDS:
        print(USAGE)
        sys.exit(0)

    command = sys.argv[1]
    rest = sys.argv[2:]
    projects_dir = parse_named_arg(rest, "--projects-dir")

    if command == "dashboard":
        cmd_dashboard(
            projects_dir=projects_dir,
            host=parse_named_arg(rest, "--host"),
            port=parse_named_arg(rest, "--port"),
            no_browser="--no-browser" in rest,
            surface=parse_named_arg(rest, "--surface"),
        )
    elif command == "port":
        cmd_port(rest[0] if rest and not rest[0].startswith("-") else None)
    elif command == "scan" and projects_dir:
        cmd_scan(projects_dir=projects_dir)
    else:
        COMMANDS[command]()


if __name__ == "__main__":
    main()
