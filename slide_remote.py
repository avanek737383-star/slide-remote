#!/usr/bin/env python3
"""
Slide Remote Server for macOS
Allows controlling presentations via Apple Watch Shortcuts or web requests.
Zero external dependencies (uses standard library only).
"""

import http.server
import json
import signal
import socket
import socketserver
import subprocess
import threading
import time
import sys
import os
import atexit
from datetime import datetime

PORT = 8765
# Tailscale Serve HTTPS port that fronts this server for phone control.
# The server listens on all interfaces (0.0.0.0:8765) and has two paths:
#   - Phone, from anywhere: Tailscale Serve HTTPS (real cert, works on
#     Wi-Fi or cellular):
#       tailscale serve --bg --https=8766 http://127.0.0.1:8765
#   - Watch / same-Wi-Fi devices: direct over the local network
#     (Bonjour http://<name>.local:8765, or this Mac's LAN IP).
SERVE_HTTPS_PORT = 8766

# Start caffeinate to prevent display sleep during presentation
caffeinate_proc = None
try:
    caffeinate_proc = subprocess.Popen(["caffeinate", "-d"])
    def cleanup_caffeinate():
        if caffeinate_proc and caffeinate_proc.poll() is None:
            caffeinate_proc.terminate()
    atexit.register(cleanup_caffeinate)
except Exception as e:
    print(f"Warning: could not start caffeinate: {e}")

def get_timestamp():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

def _focus_script(action_line):
    """AppleScript preamble: decide which app should receive the key.

    If a presentation-capable app (ONLYOFFICE / Keynote / PowerPoint /
    Safari) is already frontmost, the key goes there untouched -- this is
    what makes Google Slides in Safari work even while ONLYOFFICE is open
    in the background. Only when something else is frontmost do we pull
    the first running presentation app forward.
    """
    return f'''
    tell application "System Events"
        set frontApp to name of first process whose frontmost is true
        set procList to name of processes
        if frontApp is in {{"ONLYOFFICE", "Keynote", "Microsoft PowerPoint", "Safari"}} then
            -- Presentation-capable app already frontmost: send the key there.
        else if procList contains "ONLYOFFICE" then
            tell application "ONLYOFFICE" to activate
        else if procList contains "Keynote" then
            tell application "Keynote" to activate
        else if procList contains "Microsoft PowerPoint" then
            tell application "Microsoft PowerPoint" to activate
        else if procList contains "Safari" then
            tell application "Safari" to activate
        end if
        delay 0.05
        {action_line}
    end tell
    '''

def trigger_key(key_code):
    """Triggers a key code via System Events in the presentation app."""
    script = _focus_script(f"key code {key_code}")
    subprocess.Popen(["osascript", "-e", script])

def trigger_char(char):
    """Triggers a character keystroke via System Events in the presentation app."""
    script = _focus_script(f'keystroke "{char}"')
    subprocess.Popen(["osascript", "-e", script])

class SlideRemoteHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format, *args):
        # Clean custom logging with exact timestamp
        print(f"[{get_timestamp()}] [Remote] {self.address_string()} - {format % args}")

    def send_quick_response(self, text):
        data = text.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Connection", "close")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(data)
        # We advertise Connection: close -- actually close, so a client that
        # keeps the socket open can never park this handler.
        self.close_connection = True

    def do_GET(self):
        path = self.path.split("?")[0].rstrip("/")

        if path in ("/next", "/n"):
            trigger_key(124)  # Right Arrow
            self.send_quick_response("NEXT")

        elif path in ("/prev", "/p", "/back"):
            trigger_key(123)  # Left Arrow
            self.send_quick_response("PREV")

        elif path in ("/blank", "/b"):
            trigger_char("b")  # Blank/unblank screen
            self.send_quick_response("BLANK")

        elif path == "/ping":
            self.send_quick_response("PONG")

        elif path == "/favicon.ico":
            # Answer the favicon request cleanly. The old code let it fall
            # into the bare 404 below (no Content-Length, keep-alive left
            # open), which parked the single-threaded server on Safari's
            # connection and wedged it for every later request.
            self.send_response(204)
            self.send_header("Content-Length", "0")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True

        elif path == "" or path == "/index.html":
            html = """<!DOCTYPE html>
<html>
<head>
<meta name="viewport" content="width=device-width, initial-scale=1.0, user-scalable=no">
<title>Slide Remote</title>
<style>
  body {
    margin: 0;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    background: #000;
    color: #fff;
    display: flex;
    flex-direction: column;
    height: 100vh;
    box-sizing: border-box;
    padding: 16px;
    user-select: none;
    -webkit-user-select: none;
  }
  .header { text-align: center; font-size: 14px; color: #888; margin-bottom: 12px; }
  .grid {
    display: grid;
    grid-template-rows: 1fr 1fr auto;
    grid-gap: 16px;
    flex: 1;
  }
  button {
    border: none;
    border-radius: 20px;
    font-size: 24px;
    font-weight: 700;
    cursor: pointer;
    touch-action: manipulation;
    transition: transform 0.08s ease, filter 0.08s ease;
  }
  button:active {
    transform: scale(0.96);
    filter: brightness(0.8);
  }
  .btn-next { background: #007aff; color: white; font-size: 36px; }
  .btn-prev { background: #333336; color: white; font-size: 30px; }
  .btn-blank { background: #222; color: #aaa; font-size: 15px; padding: 10px 0; border-radius: 12px; }
</style>
</head>
<body>
<div class="header">Mac Slide Remote Connected</div>
<div class="header" id="wlstatus"></div>
<div class="grid">
  <button class="btn-next" onclick="act('/next')">NEXT &#9654;</button>
  <button class="btn-prev" onclick="act('/prev')">&#9664; PREV</button>
  <button class="btn-blank" onclick="act('/blank')">BLACK SCREEN</button>
</div>
<script>
function act(ep) {
  keepAwake();
  if (window.navigator && window.navigator.vibrate) navigator.vibrate(30);
  fetch(ep).catch(e => console.log(e));
}
let wakeLock = null;
let wlRequesting = false;
async function keepAwake() {
  if (wlRequesting) return;
  if (wakeLock && !wakeLock.released) return;
  if (!("wakeLock" in navigator)) {
    document.getElementById("wlstatus").textContent = "Wake lock not supported in this browser";
    return;
  }
  wlRequesting = true;
  try {
    wakeLock = await navigator.wakeLock.request("screen");
    document.getElementById("wlstatus").textContent = "Screen staying awake";
    wakeLock.addEventListener("release", () => {
      wakeLock = null;
      if (document.visibilityState === "visible") keepAwake();
    });
  } catch (e) {
    console.log(e);
    document.getElementById("wlstatus").textContent = "Screen may dim — tap NEXT or PREV once";
  } finally {
    wlRequesting = false;
  }
}
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible") keepAwake();
});
window.addEventListener("focus", keepAwake);
window.addEventListener("pageshow", keepAwake);
setInterval(() => {
  if (document.visibilityState === "visible") keepAwake();
}, 10000);
keepAwake();
</script>
</body>
</html>"""
            data = html.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(data)
            self.close_connection = True

        else:
            body = b"Not Found"
            self.send_response(404)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)
            self.close_connection = True

    def do_POST(self):
        self.do_GET()

class ThreadingTCPServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    # Threaded so one slow or parked client connection can never block
    # every other request (the original single-threaded server wedged
    # permanently on the first keep-alive connection).
    daemon_threads = True
    allow_reuse_address = True

def get_wifi_ip():
    """Gets the active Wi-Fi IP address dynamically using macOS ipconfig."""
    for iface in ["en0", "en1"]:
        try:
            ip = subprocess.check_output(["ipconfig", "getifaddr", iface], stderr=subprocess.DEVNULL).decode().strip()
            if ip:
                return ip
        except Exception:
            pass
    return None

def copy_to_clipboard(text):
    """Copies text to macOS clipboard (and Universal Clipboard for iPhone)."""
    try:
        p = subprocess.Popen(["pbcopy"], stdin=subprocess.PIPE)
        p.communicate(input=text.encode("utf-8"))
    except Exception:
        pass

def get_tailscale_info():
    """Gets this Mac's Tailscale IPv4, local hostname, and MagicDNS name."""
    tailscale_ip = None
    local_name = ""
    dns_name = ""

    try:
        ts_out = subprocess.check_output(["/opt/homebrew/bin/tailscale", "ip", "-4"], stderr=subprocess.DEVNULL).decode().strip()
        if ts_out:
            tailscale_ip = ts_out.splitlines()[0].strip()
    except Exception:
        pass

    try:
        status = subprocess.check_output(["/opt/homebrew/bin/tailscale", "status", "--json"], stderr=subprocess.DEVNULL).decode()
        dns_name = json.loads(status).get("Self", {}).get("DNSName", "").rstrip(".")
    except Exception:
        pass

    try:
        local_name = subprocess.check_output(["scutil", "--get", "LocalHostName"]).decode().strip()
    except Exception:
        pass

    return tailscale_ip, local_name, dns_name

def serve_mapping_ok():
    """True if Tailscale Serve already maps our HTTPS port to this server."""
    try:
        out = subprocess.check_output(["/opt/homebrew/bin/tailscale", "serve", "status", "--json"], stderr=subprocess.DEVNULL).decode()
        web = json.loads(out).get("Web", {})
        for hostport, cfg in web.items():
            if hostport.endswith(f":{SERVE_HTTPS_PORT}"):
                for handler in cfg.get("Handlers", {}).values():
                    if handler.get("Proxy", "").rstrip("/").endswith(f":{PORT}"):
                        return True
    except Exception:
        pass
    return False

def run():
    tailscale_ip, local_name, dns_name = get_tailscale_info()
    # All interfaces: Tailscale Serve HTTPS proxies to this port for the
    # phone (see SERVE_HTTPS_PORT), and the Watch / same-Wi-Fi devices
    # reach the same port directly over the local network.
    server_address = ("", PORT)

    httpd = ThreadingTCPServer(server_address, SlideRemoteHandler)

    phone_url = None
    if dns_name:
        phone_url = f"https://{dns_name}:{SERVE_HTTPS_PORT}/next"
    local_url = f"http://localhost:{PORT}"
    if phone_url:
        copy_to_clipboard(phone_url)

    print("\n" + "="*58)
    print("  🚀 SLIDE REMOTE SERVER IS LIVE")
    print("="*58)
    print(f"[{get_timestamp()}] Display sleep prevented (caffeinate -d active)")

    if phone_url:
        print(f"[{get_timestamp()}] Copied URL to Universal Clipboard! (Paste on iPhone)")
        print(f"\n📱 PHONE — TAILSCALE HTTPS (works anywhere, Wi-Fi or cellular):")
        print(f"   {phone_url}")
        if not serve_mapping_ok():
            print(f"\n⚠️  Tailscale Serve is NOT forwarding :{SERVE_HTTPS_PORT} to this server yet. Run once:")
            print(f"   tailscale serve --bg --https={SERVE_HTTPS_PORT} http://127.0.0.1:{PORT}")
    else:
        print(f"\n⚠️  Could not determine this Mac's Tailscale DNS name.")
        print(f"   Check that Tailscale is running; the phone URL depends on it.")

    print(f"\n⌚ LOCAL NETWORK (Watch + same-Wi-Fi devices):")
    if local_name:
        print(f"   http://{local_name}.local:{PORT}/next")
    lan_ip = get_wifi_ip()
    if lan_ip:
        print(f"   http://{lan_ip}:{PORT}/next")

    print("\n👉 Endpoints:")
    print(f"   - Advance Slide:   /next")
    print(f"   - Previous Slide:  /prev")
    print(f"   - Blank Screen:    /blank")
    print(f"   - Web UI (this Mac only): {local_url}")
    print("\n💡 Press Ctrl+C to stop.")
    print("="*58 + "\n")

    # Single-shot shutdown: the first SIGINT/SIGTERM prints once and stops
    # the server; any further signals are ignored, so cleanup can never
    # re-fire and spam the terminal.
    stop_state = {"requested": False}

    def _handle_signal(signum, frame):
        if stop_state["requested"]:
            return
        stop_state["requested"] = True
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        print(f"\n[{get_timestamp()}] Stopping server...")
        threading.Thread(target=httpd.shutdown, daemon=True).start()

    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)

    try:
        httpd.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        if not stop_state["requested"]:
            stop_state["requested"] = True
            print(f"\n[{get_timestamp()}] Stopping server...")
    finally:
        try:
            httpd.server_close()
        except Exception:
            pass
        if caffeinate_proc:
            caffeinate_proc.terminate()

if __name__ == "__main__":
    run()
