"""A single cinema presale alert, driven by private repository secrets."""
import argparse
import base64
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import format_datetime
import json
import os
import re
import smtplib
import ssl
import sys
import time
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

CHINA = timezone(timedelta(hours=8))


class MonitorError(Exception):
    pass


def now():
    return datetime.now(CHINA)


def stamp():
    return now().isoformat(timespec="seconds")


def config():
    c = json.loads(os.environ["MONITOR_CONFIG"])
    for key in ("movie_id", "cinema_id", "city_id", "smtp_port"):
        if type(c.get(key)) is not int or c[key] <= 0:
            raise MonitorError("Invalid numeric configuration")
    for key in ("movie_name", "cinema_name", "smtp_host", "smtp_user", "recipient"):
        if not isinstance(c.get(key), str) or not c[key].strip() or any(x in c[key] for x in "\r\n"):
            raise MonitorError("Invalid text configuration")
    if not re.fullmatch(r"[a-f0-9]{32}", c.get("monitor_key", "")):
        raise MonitorError("A private random monitor_key is required")
    if not os.environ.get("SMTP_PASSWORD"):
        raise MonitorError("SMTP_PASSWORD is missing")
    return c


def booking_url(c):
    return "https://m.maoyan.com/mtrade/cinema/cinema?" + urlencode({
        "cinemaId": c["cinema_id"], "movieId": c["movie_id"], "ci": c["city_id"]})


def fetch(c):
    query = urlencode({"cinemaId": c["cinema_id"], "ci": c["city_id"],
                       "channelId": 4, "_": int(time.time())})
    request = Request("https://m.maoyan.com/mtrade/cinema/cinema/shows.json?" + query,
                      headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json",
                               "Referer": booking_url(c), "x-ta": "1",
                               "Cache-Control": "no-cache"})
    with urlopen(request, timeout=20) as response:
        raw = response.read(4_000_001)
        if len(raw) > 4_000_000:
            raise MonitorError("Unexpectedly large response")
        return json.loads(raw)


def available_shows(payload, c, at=None):
    at = at or now()
    if not isinstance(payload, dict) or payload.get("success") is not True:
        raise MonitorError("Ticket service did not return success")
    data = payload.get("data")
    if not isinstance(data, dict) or str(data.get("cinemaId")) != str(c["cinema_id"]):
        raise MonitorError("Cinema identifier mismatch")
    if data.get("cinemaName") != c["cinema_name"]:
        raise MonitorError("Cinema name changed")
    if type(data.get("sell")) is not bool or not isinstance(data.get("movies"), list):
        raise MonitorError("Ticket response structure changed")
    if not data["sell"]:
        return []
    result = []
    for movie in data["movies"]:
        if not isinstance(movie, dict) or "id" not in movie:
            raise MonitorError("Movie data structure changed")
        if str(movie["id"]) != str(c["movie_id"]):
            continue
        if not isinstance(movie.get("nm"), str) or c["movie_name"] not in movie["nm"].replace(" ", ""):
            raise MonitorError("Movie name changed")
        if not isinstance(movie.get("shows"), list):
            raise MonitorError("Show list missing")
        for day in movie["shows"]:
            if not isinstance(day, dict) or not isinstance(day.get("plist"), list):
                raise MonitorError("Show list structure changed")
            for row in day["plist"]:
                # Current Maoyan button labels: 0=buy, 1=full, 2/3=closed, 5=offer.
                if not isinstance(row, dict) or type(row.get("ticketStatus")) is not int or row["ticketStatus"] not in (0, 1, 2, 3, 5):
                    raise MonitorError("Unknown ticket state")
                if row["ticketStatus"] not in (0, 5) or row.get("forbiddenTip") or row.get("enterShowSeat", 1) != 1:
                    continue
                if not all(row.get(k) for k in ("seqNo", "dt", "tm", "th")):
                    raise MonitorError("Purchasable show has incomplete data")
                show_time = datetime.fromisoformat(f'{row["dt"]}T{row["tm"]}').replace(tzinfo=CHINA)
                if show_time > at:
                    result.append({k: row.get(k, "") for k in ("dt", "tm", "th", "tp", "lang")})
    return sorted(result, key=lambda r: (r["dt"], r["tm"], r["th"]))


def github(method, suffix, body=None):
    repo = os.environ["GITHUB_REPOSITORY"]
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
        raise MonitorError("Invalid repository")
    headers = {"Authorization": "Bearer " + os.environ["GH_TOKEN"],
               "Accept": "application/vnd.github+json", "User-Agent": "presale-monitor",
               "Content-Type": "application/json",
               "X-GitHub-Api-Version": "2022-11-28"}
    data = json.dumps(body).encode() if body is not None else None
    req = Request(f"https://api.github.com/repos/{repo}/{suffix}",
                  data=data, method=method, headers=headers)
    with urlopen(req, timeout=20) as response:
        content = response.read()
    return json.loads(content) if content else None


def load_state(c):
    try:
        record = github("GET", f'contents/state/{c["monitor_key"]}.json')
    except HTTPError as exc:
        if exc.code == 404:
            return {}, None
        raise
    state = json.loads(base64.b64decode(record["content"]))
    if not isinstance(state, dict) or set(state) - {"first_detected_at", "notified_at"}:
        raise MonitorError("Unexpected saved state")
    return state, record["sha"]


def save_state(c, state, sha):
    # Only timestamps go in public Git history; target and contact remain secret.
    if set(state) - {"first_detected_at", "notified_at"}:
        raise MonitorError("Refusing to publish private state")
    body = {"message": "Record notification progress",
            "content": base64.b64encode(json.dumps(state).encode()).decode()}
    if sha:
        body["sha"] = sha
    result = github("PUT", f'contents/state/{c["monitor_key"]}.json', body)
    return result["content"]["sha"]


def send_email(c, subject, body, event):
    msg = EmailMessage()
    msg["From"] = c["smtp_user"]
    msg["To"] = c["recipient"]
    msg["Subject"] = subject
    msg["Date"] = format_datetime(now())
    domain = c["smtp_user"].rsplit("@", 1)[-1]
    msg["Message-ID"] = f'<presale-{c["monitor_key"]}-{event}@{domain}>'
    msg.set_content(body)
    server = smtplib.SMTP_SSL(c["smtp_host"], c["smtp_port"],
                             context=ssl.create_default_context(), timeout=25)
    try:
        server.login(c["smtp_user"], os.environ["SMTP_PASSWORD"])
        if server.send_message(msg):
            raise MonitorError("Recipient was rejected")
    finally:
        server.close()


def disable():
    github("PUT", "actions/workflows/monitor.yml/disable")


def run(c, mode):
    if mode == "test":
        available_shows(fetch(c), c)
        send_email(c, "【云端测试】电影预售提醒已连通",
            f'这是测试邮件，不代表影片已开售。\n\n电影：{c["movie_name"]}\n'
            f'影院：{c["cinema_name"]}\n时间（北京时间）：{stamp()}\n\n'
            '云端已成功读取影院排片并连接邮箱。定时检查设置为每 5 分钟一次；'
            'GitHub 排队时可能延迟更久。无需个人电脑开机。\n', str(time.time_ns()))
        print("Cloud ticket-source check and SMTP delivery succeeded.")
        return
    state, sha = load_state(c)
    if state.get("notified_at"):
        disable()
        print("Previously delivered; schedule disabled.")
        return
    if not state.get("first_detected_at"):
        if not available_shows(fetch(c), c):
            print("No purchasable show found. Check complete.")
            return
        state["first_detected_at"] = stamp()
        sha = save_state(c, state, sha)
    send_email(c, f'【开售提醒】{c["movie_name"]}',
        f'发现《{c["movie_name"]}》在 {c["cinema_name"]} 出现可购场次。\n\n'
        f'首次发现（北京时间）：{state["first_detected_at"]}\n'
        f'发送时间（北京时间）：{stamp()}\n\n打开猫眼查看并购票：\n{booking_url(c)}\n\n'
        '以上是首次发现时的状态；邮件可能经过重试，余票、场次和价格以当前购票页面为准。\n',
        "available")
    state["notified_at"] = stamp()
    save_state(c, state, sha)
    disable()
    print("Presale notification delivered; schedule disabled.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("run", "test"), default="run", nargs="?")
    args = parser.parse_args()
    try:
        run(config(), args.mode)
    except Exception as exc:
        # Never print API URLs, response bodies, mailbox names or credentials.
        label = str(exc) if isinstance(exc, MonitorError) else type(exc).__name__
        if isinstance(exc, HTTPError):
            label += f" (HTTP {exc.code})"
        elif isinstance(exc, smtplib.SMTPResponseException):
            label += f" (SMTP {exc.smtp_code})"
        print("Monitor failed: " + label, file=sys.stderr)
        sys.exit(1)
