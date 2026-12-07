"""Local prompt-writing desktop app. Python 3.10+."""
import argparse
import hmac
import json
import os
from pathlib import Path
import secrets
import sqlite3
import subprocess
import sys
import threading
import time
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
import webbrowser

ROOT = Path(__file__).resolve().parent
ASSETS = {"/": ("index.html", "text/html"), "/styles.css": ("styles.css", "text/css"),
          "/ui.js": ("ui.js", "text/javascript")}
SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations(id INTEGER PRIMARY KEY, title TEXT NOT NULL, updated_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS turns(id INTEGER PRIMARY KEY, conversation_id INTEGER NOT NULL REFERENCES conversations(id),
 user_text TEXT NOT NULL, attempt INTEGER NOT NULL DEFAULT 1, status TEXT NOT NULL DEFAULT 'pending',
 prompt TEXT NOT NULL DEFAULT '', questions TEXT NOT NULL DEFAULT '[]', error TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS turns_by_conversation ON turns(conversation_id,id);
"""


class Problem(Exception):
    pass


def data_dir():
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local")
    elif sys.platform == "darwin":
        base = Path.home() / "Library/Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    return base / "prompt-agent"


def settings():
    conf = {}
    path = ROOT / ".env"
    if path.exists():
        for line in path.read_text("utf-8-sig").splitlines():
            if "=" in line and not line.strip().startswith("#"):
                k, v = line.split("=", 1)
                conf[k.strip()] = v.strip().strip("\"'")
    return {**conf, **os.environ}


def ready(text):
    return {"status": "ready", "prompt": text, "questions": []}


def generate(history, demo):
    if demo:
        latest = history[-1]["content"]
        if latest == "演示失败":
            raise Problem("模拟请求失败。可以重试，或发送一条新需求。")
        if latest == "演示澄清":
            return {"status": "clarify", "prompt": "", "questions": ["这份提示词要帮助谁完成什么任务？"]}
        brief = history[0]["content"]
        text = f"根据以下需求，生成一份可直接使用的交付物。\n\n需求\n{brief}"
        if len(history) > 1:
            revisions = [m["content"] for m in history[1:] if m["role"] == "user"]
            text += "\n\n补充要求\n" + "\n".join(revisions)
        return ready(text)
    conf = settings()
    if not conf.get("DEEPSEEK_API_KEY"):
        raise Problem("请在项目目录的 .env 中填写 DEEPSEEK_API_KEY，然后点重试。")
    skill = (ROOT / "skills/draft-prompts/SKILL.md").read_text("utf-8").split("---", 2)[-1]
    messages = [{"role": "system", "content": skill + "\n本次调用使用 JSON 模式。"}, *history]
    body = {"model": conf.get("DEEPSEEK_MODEL") or "deepseek-flash", "messages": messages,
            "thinking": {"type": "disabled"}, "response_format": {"type": "json_object"}, "max_tokens": 4096}
    request = Request("https://api.deepseek.com/chat/completions", data=json.dumps(body).encode(),
                      headers={"Authorization": "Bearer " + conf["DEEPSEEK_API_KEY"], "Content-Type": "application/json"})
    try:
        with urlopen(request, timeout=60) as response:
            choice = json.load(response)["choices"][0]
        if choice["finish_reason"] != "stop":
            raise Problem("回复未生成完整。可以重试或缩短需求。")
        obj = json.loads(choice["message"]["content"])
        status, prompt, qs = obj["status"], obj["prompt"], obj["questions"]
        if status == "ready" and isinstance(prompt, str) and prompt.strip() and qs == []:
            return ready(prompt)
        if status == "clarify" and prompt == "" and isinstance(qs, list) and 1 <= len(qs) <= 3:
            if all(isinstance(q, str) and q.strip() for q in qs):
                return {"status": status, "prompt": "", "questions": qs}
    except HTTPError as exc:
        exc.close()
        hint = {401: "请检查 API Key", 402: "请检查账户余额", 429: "请稍后重试"}
        raise Problem(f"DeepSeek 请求失败（{exc.code}）。{hint.get(exc.code, '请检查配置后重试')}。") from exc
    except (OSError, URLError) as exc:
        raise Problem("连接 DeepSeek 失败，请检查网络后重试。") from exc
    except (KeyError, IndexError, TypeError, ValueError):
        pass
    raise Problem("模型回复格式不完整，请重试。")


class Agent:
    def __init__(self, directory, demo):
        directory.mkdir(parents=True, exist_ok=True)
        self.path = directory / ("demo.sqlite3" if demo else "chat.sqlite3")
        self.demo = demo
        self.active = set()
        self.lock = threading.RLock()
        with closing(self.connect()) as db:
            db.executescript(SCHEMA)
            if not db.execute("SELECT 1 FROM conversations LIMIT 1").fetchone():
                self.new(db)

    def connect(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        return db

    def new(self, db):
        with db:
            return db.execute("INSERT INTO conversations(title,updated_at) VALUES (?,?)",
                              ("新对话", time.time())).lastrowid

    def snapshot(self, db, cid):
        chats = [dict(r) for r in db.execute("SELECT id,title FROM conversations ORDER BY updated_at DESC,id DESC")]
        if cid is None:
            cid = chats[0]["id"]
        if cid not in {c["id"] for c in chats}:
            raise Problem("未找到会话。")
        rows = []
        for row in db.execute("SELECT * FROM turns WHERE conversation_id=? ORDER BY id", (cid,)):
            item = dict(row)
            item["questions"] = json.loads(item["questions"])
            if item["status"] == "pending" and (item["id"],item["attempt"]) not in self.active:
                item.update(status="error", error="上次生成已中断，可以重试。")
            rows.append(item)
        return dict(chats=chats, current=cid, turns=rows, demo=self.demo)

    def dispatch(self, action, args):
        with self.lock, closing(self.connect()) as db:
            cid = args.get("id")
            if action == "new":
                cid = self.new(db)
            elif action in ("send", "retry"):
                snapshot = self.snapshot(db, cid)
                cid = snapshot["current"]
                last = snapshot["turns"][-1] if snapshot["turns"] else None
                if last and last["status"] == "pending":
                    raise Problem("当前会话正在生成。")
                with db:
                    if action == "send":
                        message = args.get("text")
                        if not isinstance(message, str) or not message.strip():
                            raise Problem("请输入需求。")
                        title = " ".join(message.split())
                        if not last:
                            db.execute("UPDATE conversations SET title=? WHERE id=?",
                                       (title[:24] + ("…" if len(title)>24 else ""), cid))
                        tid = db.execute("INSERT INTO turns(conversation_id,user_text) VALUES (?,?)",
                                         (cid,message)).lastrowid
                        attempt = 1
                    else:
                        if not last or last["id"] != args.get("turn") or last["status"] != "error":
                            raise Problem("该消息已经更新，请查看最新结果。")
                        tid, attempt = last["id"], last["attempt"] + 1
                        changed = db.execute("UPDATE turns SET status='pending',error='',attempt=? "
                                             "WHERE id=? AND attempt=? AND status IN ('pending','error')",
                                             (attempt, tid, last["attempt"]))
                        if not changed.rowcount:
                            raise Problem("该消息已经更新。")
                    db.execute("UPDATE conversations SET updated_at=? WHERE id=?", (time.time(),cid))
                history = []
                for row in db.execute("SELECT * FROM turns WHERE conversation_id=? AND id<=? ORDER BY id",(cid,tid)):
                    history.append({"role":"user","content":row["user_text"]})
                    if row["status"] in ("ready","clarify"):
                        result = dict(status=row["status"],prompt=row["prompt"],questions=json.loads(row["questions"]))
                        history.append({"role":"assistant","content":json.dumps(result,ensure_ascii=False)})
                self.active.add((tid,attempt))
                threading.Thread(target=self.work,args=(tid,attempt,history),daemon=True).start()
            elif action != "state":
                raise Problem("未知操作。")
            return self.snapshot(db,cid)

    def work(self, tid, attempt, history):
        try:
            result = generate(history,self.demo)
            error = ""
        except Exception as exc:
            result = dict(status="error",prompt="",questions=[])
            error = str(exc) if isinstance(exc,Problem) else "生成失败，请检查配置后重试。"
        with self.lock:
            try:
                with closing(self.connect()) as db, db:
                    db.execute("UPDATE turns SET status=?,prompt=?,questions=?,error=? WHERE id=? AND attempt=?",
                               (result["status"],result["prompt"],json.dumps(result["questions"]),error,tid,attempt))
            finally:
                self.active.discard((tid,attempt))


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, status, mime, content):
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("Content-Security-Policy","default-src 'self'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'")
        self.end_headers()
        self.wfile.write(content)

    def do_GET(self):
        if self.headers.get("Host") != self.server.host or self.path not in ASSETS:
            return self.send_error(404)
        name, mime = ASSETS[self.path]
        content = (ROOT / "ui" / name).read_bytes()
        if name == "index.html":
            content = content.replace(b"__TOKEN__", self.server.token.encode())
        self.reply(200,mime,content)

    def do_POST(self):
        if (self.headers.get("Host") != self.server.host or self.path != "/api" or
            self.headers.get("Origin") != "http://" + self.server.host or
            not hmac.compare_digest(self.headers.get("X-App-Token",""),self.server.token)):
            return self.send_error(403)
        try:
            length = int(self.headers.get("Content-Length",0))
            if not 0 < length <= 2_000_000:
                raise Problem("输入过长或为空。")
            args = json.loads(self.rfile.read(length))
            result = self.server.agent.dispatch(args["action"],args)
            self.reply(200,"application/json",json.dumps(result).encode())
        except (Problem, ValueError, TypeError, KeyError) as exc:
            self.reply(400,"application/json",json.dumps({"error":str(exc)}).encode())


def launch(url):
    if sys.platform == "win32":
        for folder in ("ProgramFiles(x86)","ProgramFiles","LOCALAPPDATA"):
            base = os.environ.get(folder)
            if base:
                edge = Path(base) / "Microsoft/Edge/Application/msedge.exe"
                if edge.is_file():
                    subprocess.Popen([str(edge),"--app=" + url])
                    return
    webbrowser.open(url)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="提示词助手")
    parser.add_argument("--demo",action="store_true")
    parser.add_argument("--data-dir",type=Path,default=data_dir())
    parser.add_argument("--no-open",action="store_true")
    args = parser.parse_args()
    with ThreadingHTTPServer(("127.0.0.1",0), Handler) as server:
        server.agent = Agent(args.data_dir,args.demo)
        server.token = secrets.token_urlsafe(32)
        server.host = f"127.0.0.1:{server.server_port}"
        url = "http://" + server.host + "/"
        print(url,flush=True)
        if not args.no_open:
            launch(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
