import argparse
import sys
import threading

from .scan import Scanner, fmt_age, stop


def list_jobs(min_age: float) -> int:
    scanner = Scanner()
    scanner.scan(min_age)  # prime cpu counters
    import time
    time.sleep(1)
    jobs = scanner.scan(min_age)
    if not jobs:
        print("Nothing running.")
        return 0
    for i, j in enumerate(jobs, 1):
        print(f"{i:>2}  {fmt_age(j.age):>6}  {j.cpu:5.1f}%  {j.mem_mb:7.0f} MB  "
              f"{j.project:<32}  [{j.kind}] {j.label[:80]}")
    return 0


def kill_job(index: int, min_age: float) -> int:
    jobs = Scanner().scan(min_age)
    if not 1 <= index <= len(jobs):
        print(f"No job {index}. Run `runwatch list`.", file=sys.stderr)
        return 1
    job = jobs[index - 1]
    stop(job)
    print(f"Stopped {job.label[:80]} ({job.project})")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(prog="runwatch")
    ap.add_argument("--min-age", type=float, default=15, help="ignore jobs younger than this (s)")
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("list", help="print running jobs (default)")
    sub.add_parser("tray", help="run the tray icon (also serves the board)")
    sub.add_parser("board", help="serve the sessions board without the tray")
    k = sub.add_parser("kill", help="stop job N from `list`")
    k.add_argument("n", type=int)
    dg = sub.add_parser("digest", help="sessions that need you, are unfinished or worth coming back to")
    dg.add_argument("--days", type=float, default=7, help="how far back counts as recent")
    dg.add_argument("--json", action="store_true", help="print JSON instead of text")
    args = ap.parse_args()

    if args.cmd == "digest":
        import json
        from .digest import build, render
        data = build(args.days)
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore  # Windows console default isn't UTF-8
        print(json.dumps(data, indent=1, ensure_ascii=False) if args.json else render(data))
        return 0

    if args.cmd == "tray":
        from .tray import run
        run(args.min_age)
        return 0
    if args.cmd == "board":
        from .board import URL, JobFeed, serve
        feed = JobFeed()
        feed.run_scanner(args.min_age)
        server = serve(feed)
        print(f"Sessions board at {URL} (Ctrl+C to stop)")
        try:
            threading.Event().wait()
        except KeyboardInterrupt:
            server.shutdown()
        return 0
    if args.cmd == "kill":
        return kill_job(args.n, args.min_age)
    return list_jobs(args.min_age)


if __name__ == "__main__":
    sys.exit(main())
