# wmforge

统一去水印编排工具：图片、视频、Live Photo 走同一套命令，默认全部本地执行，不调用远程服务。

## 能力

| 媒体 | 默认处理 | 可选后端 |
|---|---|---|
| 图片（jpg/png/webp/heic 等） | OpenCV Telea inpaint | IOPaint HTTP（LaMa / PowerPaint 等） |
| 视频（mp4/mov/m4v） | FFmpeg delogo，支持按时间段分段 | ProPainter 命令模板 |
| Live Photo | 拆成封面图 + MOV，分别去水印后保留 ContentIdentifier | 同图片 / 视频后端 |
| QC | 前后逐秒对比联系图 | - |

水印位置支持两种来源：

- 手动指定 `--box x,y,w,h`；动态水印用 `--box x,y,w,h,start,end`，可重复传多个。
- 视频可用 `detect` 命令做多帧静态像素差检测，结果仅供参考，精确场景以手动框选为准。

## 安装

本项目需要 Python 3.10+。在仓库根目录执行：

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -e .
```

如果安装时卡在国内镜像，可临时指定 PyPI：

```bash
set PIP_INDEX_URL=https://pypi.org/simple
pip install -e .
```

依赖说明：

- `numpy` / `opencv-python-headless` / `Pillow`：检测、修复、QC 联系图。
- `imageio-ffmpeg`：自带 ffmpeg 二进制，视频处理不需要单独装 ffmpeg。
- `exiftool`：可选。本机没装时 Live Photo 会把 ContentIdentifier 以原始字节追加并告警；要写入 iOS 可识别的 EXIF / QuickTime 标签需安装 exiftool。

检查环境：

```bash
python -m wmforge doctor
```

示例输出会列出 numpy、cv2、PIL、imageio-ffmpeg、ffmpeg 的可用性，以及 IOPaint / ProPainter 是否就绪。

## 命令

### 1. 检测视频水印区域

```bash
python -m wmforge detect --video input.mp4
```

可选参数：

```bash
python -m wmforge detect --video input.mp4 --frames 16 --global-diff 8 --pixel-diff 14
```

返回 JSON 区域列表，字段为 `x`、`y`、`width`、`height`、`start_sec`、`end_sec`。

### 2. 清理图片

```bash
python -m wmforge clean \
  --input photo.jpg \
  --output photo_clean.jpg \
  --box 100,80,220,60
```

多区域：

```bash
python -m wmforge clean --input photo.jpg --output photo_clean.jpg \
  --box 100,80,220,60 \
  --box 900,40,300,90
```

### 3. 清理视频

固定位置水印：

```bash
python -m wmforge clean \
  --input input.mp4 \
  --output output.mp4 \
  --box 540,1195,165,55 \
  --qc-dir ./qc
```

动态水印（分段处理，最后拼接）：

```bash
python -m wmforge clean \
  --input input.mp4 \
  --output output.mp4 \
  --box 540,1195,165,55,0,3.5 \
  --box 30,480,160,210,3.5,8.0 \
  --qc-dir ./qc
```

`--qc-dir` 会生成 `output_clean_qc.png`，左列为处理前、右列为处理后。`--box` 的坐标系原点在左上角。

### 4. 清理 Live Photo

处理一个目录里同名的封面图和 MOV（如 `IMG_0001.HEIC` + `IMG_0001.MOV`）：

```bash
python -m wmforge live \
  --input-dir ./album \
  --output-dir ./album_clean \
  --still-box 10,20,100,40 \
  --video-box 8,8,40,12
```

处理显式指定的一对：

```bash
python -m wmforge live \
  --still IMG_0001.HEIC \
  --video IMG_0001.MOV \
  --output-dir ./out \
  --still-box 10,20,100,40 \
  --video-box 8,8,40,12
```

输出路径为 `./out/IMG_0001/IMG_0001.jpg` 与 `./out/IMG_0001/IMG_0001.mov`。HEIC 封面会转存为 JPG；如果检测到 ContentIdentifier 变化或丢失，JSON 的 `warning_list` 会给出提示。

### 5. 单独生成 QC 联系图

```bash
python -m wmforge qc \
  --before input.mp4 \
  --after output.mp4 \
  --out ./qc/manual_qc.png \
  --timestamps 0,1,3,6
```

图片也可以作为 `--before` / `--after` 传入。

## 可选后端

默认 `--backend auto` 走本地 OpenCV / FFmpeg，不发任何 HTTP 请求。

### IOPaint

先在本机启动服务：

```bash
iopaint start --model=lama --device=cuda --port=8080
```

然后：

```bash
python -m wmforge clean --input photo.jpg --output photo_clean.jpg \
  --box 100,80,220,60 --backend iopaint --iopaint-url http://127.0.0.1:8080
```

IOPaint 服务地址默认是 `http://127.0.0.1:8080`。图片会以 multipart POST 发到该地址，仍在本机。

### ProPainter

项目不内置 ProPainter 源码，只接受本地命令模板：

```bash
python -m wmforge clean --input input.mp4 --output output.mp4 \
  --box 8,8,40,12 \
  --backend propainter \
  --propainter-cmd "python D:/tools/propainter/inference.py --input {input} --output {output} --mask {mask}"
```

占位符：

- `{input}`：原视频路径
- `{output}`：输出视频路径
- `{mask}`：按 `--box` 生成的静态遮罩 PNG 路径

## 项目结构

```text
wmforge/
  cli.py         # doctor / detect / clean / live / qc 命令
  constants.py   # 阈值、超时、ffmpeg 与 exiftool 常量
  models.py      # dataclass 数据载体
  tools.py       # 外部工具解析与子进程执行
  detect.py      # 多帧静态区域检测
  repair.py      # OpenCV / IOPaint / FFmpeg delogo / ProPainter 适配器
  livephoto.py   # Live Photo 配对、UUID 回填
  qc.py          # 前后对比联系图
  pipeline.py    # 图片/视频统一入口
  tests/         # 合成媒体端到端测试
```

## 测试

```bash
pytest -q tests
```

测试会临时生成带水印的图片和视频，覆盖 detect、图片修复、视频 delogo、Live Photo 配对、QC 联系图，不需要下载模型。
