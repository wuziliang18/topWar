# Top War 挂机脚本

网页版 Top War（h5.topwargame.com）的挂机脚本。用单独的 Chrome 窗口跑，通过 Chrome DevTools Protocol 截图和点击，不占真实鼠标键盘，窗口被挡住也能跑。

## 1 环境

### 1.1 依赖

- macOS，装了 Google Chrome
- Python 3（开发用的 3.14）
- 文字识别用 macOS 自带的 Vision，不用装 OCR 引擎

### 1.2 安装

```bash
cd ~/topwar-bot
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

### 1.3 首次登录

1. `./tw chrome` 打开挂机专用 Chrome，资料目录是 `chrome-profile/`，和平时用的 Chrome 分开
2. 在这个窗口里点 LOGIN WITH GOOGLE，登自己的号
3. 进游戏后确认左上角是自己的号，之后再开就会直接进

注意:没登录就打开游戏页面，游戏会自动建一个游客号。所以第一次打开后先登录，别刷新。

注意:同一个号别在两个浏览器里同时开，会互相顶下线。

## 2 命令

都在项目目录下执行。

| 命令 | 作用 |
|---|---|
| `./tw start` | 没开 Chrome 就先开，再在后台启动脚本 |
| `./tw stop` | 停止脚本，Chrome 不关 |
| `./tw restart` | 重启脚本 |
| `./tw pause` | 暂停：脚本不再点击，可以自己上手玩 |
| `./tw resume` | 继续挂机 |
| `./tw status` | 看 Chrome 和脚本状态，加最近 5 行日志 |
| `./tw log` | 实时看日志 |
| `./tw once` | 前台跑一轮，调试用 |
| `./tw chrome` | 只开 Chrome |

自己玩之前先 `./tw pause`，玩完 `./tw resume`。不暂停的话，两边同时点会互相干扰，镜头也会乱跑。

## 3 每轮做什么

每 90 秒一轮，按顺序：

1. 关弹窗，回到基地画面
2. 以司令部头上的烧瓶气泡为锚点，把镜头拉回固定位置
3. 收金矿上的金币气泡
4. 领任务栏里已完成的任务奖励，没完成的不点
5. 打开简易指挥所，研究所有带红点的科技
6. 合并屏幕上一样的兵和兵工厂
7. 合并同等级的金矿

## 4 不做的事

- 不花钻石、不充值、不买礼包
- 不打仗。探索新地块要打仗，脚本不点「战斗」
- 兵工厂上方左边的图标是付费礼包「新兵增援权益」，脚本不点

## 5 识别原理

### 5.1 模板

`tpl_*.png` 是截下来的小图，用 OpenCV 模板匹配找位置。地图能缩放，匹配时按 0.5 到 1.7 倍多试几个比例。

| 文件 | 内容 |
|---|---|
| `tpl_coin.png`、`tpl_coin2.png` | 金币气泡 |
| `tpl_mine_<等级>.png` | 各等级金矿 |
| `tpl_u_*.png` | 兵和兵工厂 |
| `tpl_u_auto_*.png` | 合并后自动截的新等级兵 |
| `tpl_x.png`、`tpl_x2.png`、`tpl_back.png` | 关闭按钮、返回箭头 |
| `tpl_ok.png`、`tpl_cancel.png` | 建造摆放的确认、取消 |
| `tpl_flask.png` | 司令部烧瓶气泡，镜头锚点 |

### 5.2 合并

- 金矿：每个等级一张模板。同等级出现两个就先点一个，再拖到另一个上。合出新等级后自动截一张 `tpl_mine_<新等级>.png`
- 兵和兵工厂：一张模板在屏幕上匹配到两个以上，就把一个拖到最近的另一个上。合并后在落点截图，存成 `tpl_u_auto_*.png`，下一轮用它找同级的兵。截到的图大部分是草地时不存
- 拖到不一样的兵上，两个兵只会换位置，不会出事

### 5.3 文字

按钮和任务栏用 Vision 识别中文，如「点击建造」「研究科技」「领取」。

## 6 文件

| 文件 | 说明 |
|---|---|
| `bot.py` | 主循环和各个步骤 |
| `cdp.py` | DevTools 连接：截图、点击、拖动。`python cdp.py shot a.png` 截一张图 |
| `ocr.py` | Vision 文字识别。`python ocr.py a.png` 打印识别结果和坐标 |
| `tw` | 启停命令 |
| `bot.log` | 运行日志 |
| `chrome-profile/` | 挂机 Chrome 的资料目录，存着登录状态，不入库 |

## 7 排查

- 日志一直是 `recenter: HQ not visible`：镜头离基地太远，手动把地图拖回基地
- 日志里一直没有 `collected`：缩放差太多，模板对不上，把地图缩放调到能看清每个兵
- 合并错了：删掉最新的 `tpl_u_auto_*.png`，再 `./tw restart`
