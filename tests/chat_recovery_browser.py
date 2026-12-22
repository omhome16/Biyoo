"""After npm run build, run with Python Playwright and Chromium."""
import json
import os
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.request import urlopen

from playwright.sync_api import sync_playwright, expect

cursor = '9007199254740993'
requests = []
resume_headers = []
bots = [dict(id=name, name=name, role="Assistant", status="IDLE", team_role="assistant",
             model_provider="demo", is_main=name == "Nova") for name in ["Nova", "Sage"]]


class Control(BaseHTTPRequestHandler):
    def do_POST(self):
        assert self.path == "/api/v1/bots/Nova/messages"
        assert json.loads(self.rfile.read(int(self.headers["Content-Length"]))) == {"content": "My notes"}
        time.sleep(.5)
        self.send_response(202)
        self.end_headers()
        self.wfile.write(b'{"status":"QUEUED","run_id":"y"}')

    def do_GET(self):
        requests.append(self.path)
        keep_open = True
        status, mime, data = 200, "application/json", "[]"
        if self.path.endswith("/bots"):
            if requests.count(self.path) == 1:
                status, data = 503, '{"detail":"Roster offline"}'
            else:
                data = json.dumps(bots)
        elif "/stream" in self.path:
            mime = "text/event-stream"
            data = 'event: stream_ready\ndata: {}\n\n'
            if "Nova" in self.path:
                attempt = sum("Nova/stream" in path for path in requests)
                frame = f'id: {cursor}\nevent: assistant_message\ndata: {{"run_id":"x","content":"Recovered"}}\n\n'
                if attempt == 1:
                    keep_open = False
                    data = "retry: 200\n\n" + frame + data
                elif attempt == 2:
                    resume_headers.append(self.headers.get("Last-Event-ID"))
                    status, data = 204, ""
                else:
                    data = frame * 2 + data
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.end_headers()
        self.wfile.write(data.encode())
        if keep_open and status == 200 and "/stream" in self.path:
            self.wfile.flush()
            time.sleep(20)


def check():
    with sync_playwright() as driver:
        browser = driver.chromium.launch(executable_path=os.getenv("CHROMIUM"))
        page = browser.new_page()
        page.goto("http://127.0.0.1:39261/")
        expect(page.get_by_text("Roster offline", exact=False).first).to_be_visible()
        expect(page.locator("#welcome-title")).to_have_count(0)
        page.get_by_text("Try again").click()
        expect(page.get_by_text("Roster offline")).to_have_count(0)
        expect(page.locator("#chat-prompt")).to_be_visible(timeout=10000)
        expect(page.locator(".stream-indicator")).to_have_text("Offline")
        assert resume_headers == [cursor], resume_headers
        page.get_by_text("Reconnect", exact=True).click()
        expect(page.locator(".stream-indicator")).to_have_text("Live")
        expect(page.get_by_text("Recovered", exact=True)).to_have_count(1)
        assert f"/api/v1/bots/Nova/stream?after={cursor}" in requests
        page.locator("#chat-prompt").fill("My notes")
        page.locator(".bot-option").last.click()
        expect(page.locator("#chat-prompt")).to_have_value("")
        page.locator(".bot-option").first.click()

        expect(page.locator("#welcome-title")).to_have_count(0)
        expect(page.locator("#chat-prompt")).to_have_value("My notes")
        expect(page.get_by_text("Recovered", exact=True)).to_have_count(1)
        expect(page.locator(".stream-indicator")).to_have_text("Live")
        with page.expect_response("**/Nova/messages") as response:
            page.get_by_role("button", name="Send", exact=True).click()
            page.locator("#chat-prompt").fill("Next task")
        assert response.value.status == 202
        expect(page.get_by_role("button", name="Send", exact=True)).to_be_visible()
        expect(page.locator("#chat-prompt")).to_have_value("Next task")
        browser.close()
        print("Chat recovery passed")


if __name__ == "__main__":
    with ThreadingHTTPServer(("127.0.0.1", 0), Control) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        web = subprocess.Popen(["node_modules/.bin/next", "start", "-H", "127.0.0.1", "-p", "39261"],
            cwd=Path(__file__).resolve().parents[1] / "frontend",
            env=dict(os.environ, BIYOO_CONTROL_URL=f"http://127.0.0.1:{server.server_port}", NEXT_TELEMETRY_DISABLED="1"))
        try:
            for _ in range(50):
                if web.poll() is not None:
                    raise RuntimeError("Next exited")
                try:
                    urlopen("http://127.0.0.1:39261/", timeout=1).close()
                    break
                except OSError:
                    time.sleep(.2)
            else:
                raise RuntimeError("Next failed to start")
            check()
        finally:
            web.terminate()
            web.wait(timeout=10)
            server.shutdown()
