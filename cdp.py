"""Talk to the dedicated Chrome via DevTools Protocol: screenshot + click without touching the real mouse."""
import base64, itertools, json, sys, time, urllib.request
import cv2, numpy as np, websocket

PORT = 9333

class Page:
    def __init__(self):
        tabs = json.load(urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json/list"))
        tab = next(t for t in tabs if t["type"] == "page" and "topwargame" in t["url"])
        self.ws = websocket.create_connection(tab["webSocketDebuggerUrl"], timeout=30, suppress_origin=True)
        self.ids = itertools.count(1)

    def call(self, method, **params):
        i = next(self.ids)
        self.ws.send(json.dumps({"id": i, "method": method, "params": params}))
        while True:
            msg = json.loads(self.ws.recv())
            if msg.get("id") == i:
                if "error" in msg:
                    raise RuntimeError(f"{method}: {msg['error']}")
                return msg.get("result", {})

    def screenshot(self):
        """BGR image in CSS pixels (scale 1)."""
        m = self.call("Page.getLayoutMetrics")["cssVisualViewport"]
        data = self.call("Page.captureScreenshot", format="png",
                         clip={"x": 0, "y": 0, "width": m["clientWidth"], "height": m["clientHeight"], "scale": 1})["data"]
        img = cv2.imdecode(np.frombuffer(base64.b64decode(data), np.uint8), cv2.IMREAD_COLOR)
        if img.shape[1] != round(m["clientWidth"]):  # retina capture comes back at device pixels
            img = cv2.resize(img, (round(m["clientWidth"]), round(m["clientHeight"])), interpolation=cv2.INTER_AREA)
        return img

    def click(self, x, y):
        for t in ("mouseMoved", "mousePressed", "mouseReleased"):
            self.call("Input.dispatchMouseEvent", type=t, x=x, y=y, button="left" if t != "mouseMoved" else "none", clickCount=1)
            time.sleep(0.05)

    def drag(self, x1, y1, x2, y2, steps=15):
        self.call("Input.dispatchMouseEvent", type="mouseMoved", x=x1, y=y1)
        self.call("Input.dispatchMouseEvent", type="mousePressed", x=x1, y=y1, button="left", clickCount=1)
        for k in range(1, steps + 1):
            self.call("Input.dispatchMouseEvent", type="mouseMoved", x=x1 + (x2 - x1) * k / steps,
                      y=y1 + (y2 - y1) * k / steps, button="left", buttons=1)
            time.sleep(0.03)
        self.call("Input.dispatchMouseEvent", type="mouseReleased", x=x2, y=y2, button="left", clickCount=1)

if __name__ == "__main__":
    p = Page()
    if sys.argv[1] == "click":
        p.click(float(sys.argv[2]), float(sys.argv[3])); time.sleep(float(sys.argv[5]) if len(sys.argv) > 5 else 1.5)
        cv2.imwrite(sys.argv[4], p.screenshot())
    elif sys.argv[1] == "shot":
        cv2.imwrite(sys.argv[2], p.screenshot())
