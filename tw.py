import subprocess, sys, time, pyautogui
WX, WY = 0, 33  # window origin in points; screenshot pixels = points*2
def shot(name):
    subprocess.run(["screencapture","-x","-R0,33,1728,1001",name],check=True)
def click(px, py):  # px,py in screenshot pixel coords
    pyautogui.click(WX+px/2, WY+py/2)
if __name__=="__main__":
    cmd=sys.argv[1]
    if cmd=="click":
        click(float(sys.argv[2]),float(sys.argv[3])); time.sleep(float(sys.argv[5]) if len(sys.argv)>5 else 1.5); shot(sys.argv[4])
    elif cmd=="shot": shot(sys.argv[2])
