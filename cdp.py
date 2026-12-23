"""Talk to the dedicated Chrome via DevTools Protocol: run JS in the game page and click without touching the real
mouse. `python cdp.py shot a.png` saves a screenshot for a human to look at."""
import base64, itertools, json, sys, time, urllib.request
import websocket

PORT = 9333
HIDE_DROPS_JS = "document.querySelectorAll('[data-twbot-drop]').forEach(e => e.style.display = 'none')"


class Page:
    def __init__(self):
        tabs = json.load(urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json/list"))
        tab = next(t for t in tabs if t["type"] == "page" and "topwargame" in t["url"])
        self.ws = websocket.create_connection(tab["webSocketDebuggerUrl"], timeout=30, suppress_origin=True)
        self.ids = itertools.count(1)

    def call(self, method, **params):
        if method == "Input.dispatchMouseEvent" and params.get("type") == "mousePressed":
            # an open 设置/建筑工具/部件/图纸 dropdown of the page's bar would take the click (and flip a switch)
            self.send("Runtime.evaluate", expression=HIDE_DROPS_JS)
        return self.send(method, **params)

    def send(self, method, **params):
        i = next(self.ids)
        self.ws.send(json.dumps({"id": i, "method": method, "params": params}))
        while True:
            msg = json.loads(self.ws.recv())
            if msg.get("id") == i:
                if "error" in msg:
                    raise RuntimeError(f"{method}: {msg['error']}")
                return msg.get("result", {})

    def click(self, x, y):
        for t in ("mouseMoved", "mousePressed", "mouseReleased"):
            self.call("Input.dispatchMouseEvent", type=t, x=x, y=y, button="left" if t != "mouseMoved" else "none", clickCount=1)
            time.sleep(0.05)


if __name__ == "__main__" and sys.argv[1:2] == ["shot"]:
    png = Page().call("Page.captureScreenshot", format="png")["data"]
    open(sys.argv[2], "wb").write(base64.b64decode(png))
