"""macOS Vision OCR (zh-Hans). Returns [(text, cx, cy, w, h)] in image pixel coords."""
import Vision, Quartz
from Foundation import NSURL

def ocr(path, min_h=0):
    url = NSURL.fileURLWithPath_(path)
    src = Quartz.CGImageSourceCreateWithURL(url, None)
    img = Quartz.CGImageSourceCreateImageAtIndex(src, 0, None)
    W, H = Quartz.CGImageGetWidth(img), Quartz.CGImageGetHeight(img)
    req = Vision.VNRecognizeTextRequest.alloc().init()
    req.setRecognitionLanguages_(["zh-Hans", "en-US"])
    req.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
    handler = Vision.VNImageRequestHandler.alloc().initWithCGImage_options_(img, None)
    handler.performRequests_error_([req], None)
    out = []
    for r in req.results() or []:
        t = r.topCandidates_(1)[0].string()
        b = r.boundingBox()  # normalized, origin bottom-left
        x, y, w, h = b.origin.x * W, (1 - b.origin.y - b.size.height) * H, b.size.width * W, b.size.height * H
        if h >= min_h:
            out.append((t, x + w / 2, y + h / 2, w, h))
    return out

if __name__ == "__main__":
    import sys
    for t in ocr(sys.argv[1]):
        print(f"{t[0]!r:30} {t[1]:.0f},{t[2]:.0f}")
