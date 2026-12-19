# -*- coding: utf-8 -*-
"""
FFmpeg 工具箱 —— 把本机 ffmpeg 变成一个顺手的图形工具

设计原则：
  * 纯标准库（tkinter），不引入 Electron / WebView，内存占用小、启动快
  * 界面自绘扁平风（卡片 + 强调色），用 tkinter 也能做出清爽样子
  * 只做「调参 → 拼命令 → 跑 ffmpeg」，所有能力都来自你本机的 ffmpeg

作者：豆包
"""

import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from tkinter import font as tkfont

APP_NAME = "FFmpeg 工具箱"
APP_VER = "2.2"
CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
CONFIG_DIR = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "FFmpegToolbox")
CONFIG_FILE = os.path.join(CONFIG_DIR, "config.json")

VIDEO_EXTS = (".mp4", ".mkv", ".mov", ".avi", ".wmv", ".flv", ".webm", ".m4v", ".ts", ".mpg", ".mpeg", ".3gp")
AUDIO_EXTS = (".mp3", ".aac", ".m4a", ".wav", ".flac", ".ogg", ".wma", ".opus")
IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff")

C = {
    "bg": "#F4F6FA",
    "card": "#FFFFFF",
    "border": "#E3E7F0",
    "text": "#161A22",
    "muted": "#6B7280",
    "faint": "#9AA1AE",
    "accent": "#3B6EF6",
    "accent_dark": "#2A57D6",
    "accent_soft": "#EAF0FE",
    "ok": "#15A34A",
    "warn": "#D97706",
    "danger": "#DC2626",
    "hover": "#F1F4FA",
    "sidebar": "#FFFFFF",
    "dark": "#1C2027",
}
F = "Microsoft YaHei UI"


# ---------------------------------------------------------------- 任务定义
CATS = [
    ("剪辑", [
        ("clips", "多段剪切", "留几段 / 挖掉几段，一次拼成一个文件", VIDEO_EXTS),
        ("speed", "变速播放", "0.5x 慢放到 4x 快进，可选保持音调", VIDEO_EXTS),
        ("mixbgm", "配乐混音", "给视频垫背景音乐，原声和音乐音量分开调", VIDEO_EXTS),
    ]),
    ("视频", [
        ("convert", "格式转换", "换容器或换编码，也可以只换壳不重编码", VIDEO_EXTS),
        ("compress", "压缩体积", "按画质或按目标体积压，手机拍的 4K 很有效", VIDEO_EXTS),
        ("trim", "剪切片段", "截取其中一段，可无损复制流", VIDEO_EXTS + AUDIO_EXTS),
        ("split", "分割多段", "按每段时长或段数切成多个文件", VIDEO_EXTS),
        ("merge", "合并视频", "多个视频首尾相接拼成一个文件", VIDEO_EXTS),
        ("stack", "双画面拼接", "两个视频并排（左右）或叠放（上下）", VIDEO_EXTS),
        ("adjust", "画面调整", "缩放、旋转、裁剪、改帧率、调音量", VIDEO_EXTS),
        ("watermark", "添加水印", "文字或图片水印，九个位置可选", VIDEO_EXTS),
        ("subtitle", "烧录字幕", "把 srt / ass 字幕压进画面", VIDEO_EXTS),
        ("gif", "转成 GIF", "两遍调色板，比默认导出清楚很多", VIDEO_EXTS),
    ]),
    ("音频", [
        ("audio", "提取 / 转换", "从视频抽音轨，或音频转格式、切一段", VIDEO_EXTS + AUDIO_EXTS),
        ("amerge", "合并音频", "多段音频接成一条", AUDIO_EXTS + VIDEO_EXTS),
    ]),
    ("图片", [
        ("image", "图片转换", "批量改格式、改尺寸、改质量", IMAGE_EXTS),
    ]),
]

TASK_MAP = {}
for _cat, _items in CATS:
    for _key, _name, _desc, _exts in _items:
        TASK_MAP[_key] = {"cat": _cat, "name": _name, "desc": _desc, "exts": _exts}

PRESETS = ["ultrafast", "veryfast", "faster", "fast", "medium", "slow", "slower"]
VENC_LABEL = {
    "复制原流（最快，不重编码）": "copy",
    "H.264（兼容性最好）": "libx264",
    "H.265（同画质体积更小）": "libx265",
    "H.264 硬件加速（NVIDIA）": "h264_nvenc",
    "H.265 硬件加速（NVIDIA）": "hevc_nvenc",
    "VP9（网页友好）": "libvpx-vp9",
}
RES_OPTS = ["保持原始", "3840（4K）", "2560（2K）", "1920（1080p）", "1280（720p）", "854（480p）"]
FPS_OPTS = ["保持原始", "60", "50", "30", "25", "24"]
AENC_OPTS = ["自动（跟随格式）", "复制原音轨", "无音频"]
AUDIO_FMT = ["mp3", "m4a", "aac", "wav", "flac", "ogg"]
POSITIONS = ["左上", "上中", "右上", "左中", "居中", "右中", "左下", "下中", "右下"]

# 处理预设：点一下把一组参数一次填好（键名与界面变量 v[...] 一致）
TASK_PRESETS = {
    "clips": [
        ("只留前 30 秒", {"clip_mode": "保留片段", "clips": "0-00:30"},
         "一行一段，直接切前 30 秒"),
        ("去掉片头 10 秒", {"clip_mode": "保留片段", "clips": "00:10-"},
         "从第 10 秒留到结尾"),
        ("挖掉中间 30–60 秒", {"clip_mode": "挖掉片段", "clips": "00:30-01:00"},
         "把广告 / 口误那一段抽掉，前后自动接上"),
    ],
    "speed": [
        ("1.25x 快一点", {"speed_rate": "1.25x", "pitch_keep": "保持原音调（推荐）"},
         "轻度加速，适合口播、网课"),
        ("1.5x", {"speed_rate": "1.5x"}, "看长视频常用档位"),
        ("2x", {"speed_rate": "2x"}, "时长减半，音调不变"),
        ("0.5x 慢放", {"speed_rate": "0.5x"}, "慢动作回看动作细节"),
    ],
    "mixbgm": [
        ("轻配乐（原声为主）", {"bgm_vol": "30", "orig_vol": "100", "fade_out": "3"},
         "音乐当背景，说话声清楚"),
        ("音乐为主", {"bgm_vol": "100", "orig_vol": "25", "fade_out": "2"},
         "适合风景 / 旅拍，原声只留一点"),
        ("只留音乐", {"bgm_vol": "100", "orig_vol": "0", "fade_out": "2"},
         "原声静音，只垫背景音乐"),
    ],
    "convert": [
        ("原样封装", {"venc": "复制原流（最快，不重编码）", "aenc": "复制原音轨"},
         "只换容器，不重编码，几秒完成、画质零损失"),
        ("通用 MP4", {"venc": "H.264（兼容性最好）", "crf": "23", "preset": "medium",
                     "res": "1920（1080p）", "abr": "192k"},
         "1080p H.264，什么设备都能放"),
        ("朋友圈小片", {"venc": "H.264（兼容性最好）", "crf": "26", "preset": "veryfast",
                      "res": "1280（720p）", "abr": "128k"},
         "720p + 快速编码，体积小、发送快"),
        ("高画质收藏", {"venc": "H.264（兼容性最好）", "crf": "18", "preset": "slow",
                      "res": "保持原始"},
         "CRF 18 慢速编码，画质优先"),
        ("H.265 省空间", {"venc": "H.265（同画质体积更小）", "crf": "26", "preset": "medium"},
         "同画质约省 30%–50% 体积，老设备可能不支持"),
    ],
    "compress": [
        ("微信发送", {"cmode": "按画质", "crf": "28", "preset": "veryfast",
                    "res": "1280（720p）", "abr": "128k"},
         "720p + CRF 28，几分钟视频压到几十 MB"),
        ("网盘备份", {"cmode": "按画质", "crf": "20", "res": "保持原始", "preset": "slow"},
         "原始分辨率、CRF 20，体积减半但看不出差别"),
        ("压到 50 MB", {"cmode": "按目标体积", "target_mb": "50"}, "按目标体积自动算码率"),
        ("压到 200 MB", {"cmode": "按目标体积", "target_mb": "200"}, "按目标体积自动算码率"),
    ],
    "stack": [
        ("左右 1080", {"stack_dir": "左右并排", "stack_size": "1080", "stack_audio": "两路混音"},
         "两边统一到 1080 高再左右拼"),
        ("上下 1080", {"stack_dir": "上下叠放", "stack_size": "1080", "stack_audio": "两路混音"},
         "两边统一到 1080 高再上下拼"),
        ("左右 720 快出", {"stack_dir": "左右并排", "stack_size": "720",
                        "preset": "veryfast"},
         "720 高、快速编码，预览用"),
    ],
    "trim": [        ("无损剪切", {"copy_mode": True}, "复制流，切点落在最近关键帧"),
        ("精确剪切", {"copy_mode": False, "crf": "20"}, "重新编码，切点精确到帧"),
    ],
    "split": [
        ("无损每 60 秒", {"smode": "每段时长", "seg_len": "60", "copy_mode": True},
         "不重编码、最快；源视频关键帧稀疏时段数会少于预期"),
        ("精确每 60 秒", {"smode": "每段时长", "seg_len": "60", "copy_mode": False},
         "重新编码并强制关键帧，每段都能独立播放"),
    ],
    "adjust": [
        ("转 720p", {"scale_w": "1280", "scale_h": "720"}, "等比缩到 720p"),
        ("竖屏 1080×1920", {"scale_w": "1080", "scale_h": "1920"}, "抖音 / 视频号竖屏"),
        ("静音", {"mute": True}, "去掉音轨"),
    ],
    "watermark": [
        ("右下角小字", {"pos": "右下", "wm_size": "36", "wm_alpha": "0.85"}, "不挡画面的常规水印"),
        ("居中大字", {"pos": "居中", "wm_size": "64", "wm_alpha": "0.6"}, "半透明大字，用于防盗"),
    ],
    "subtitle": [
        ("常规字幕", {"sub_size": "24", "sub_outline": "2", "sub_pos": "底部"}, "底部白字黑边"),
        ("大号字幕", {"sub_size": "36", "sub_outline": "3", "sub_pos": "底部"}, "小屏 / 手机竖屏更清楚"),
    ],
    "gif": [
        ("表情包 320", {"gif_w": "320", "gif_fps": "12"}, "体积小，适合聊天表情"),
        ("高清 GIF 640", {"gif_w": "640", "gif_fps": "20"}, "更清楚，但文件会大好几倍"),
    ],
    "audio": [
        ("手机听歌 192k", {"afmt": "mp3", "abr": "192k", "ar": "自动", "ch": "自动"}, "体积和音质平衡"),
        ("高保真 320k", {"afmt": "mp3", "abr": "320k"}, "MP3 最高码率"),
        ("无损 FLAC", {"afmt": "flac"}, "体积大，适合收藏"),
        ("语音播客", {"afmt": "mp3", "abr": "96k", "ch": "单声道"}, "口播 / 课程足够，体积最小"),
        ("原样提取", {"afmt": "copy"}, "不重编码，音轨原样取出（体积等于原音轨）"),
    ],
    "amerge": [
        ("MP3 192k", {"afmt": "mp3", "abr": "192k"}, "统一成 MP3 再拼接"),
    ],
    "image": [
        ("网页 WebP", {"ifmt": "webp", "img_w": "1600"}, "网页用，体积小"),
        ("微信 JPG", {"ifmt": "jpg", "img_w": "1280", "img_q": "5"}, "长边 1280，质量中等"),
        ("无损 PNG", {"ifmt": "png"}, "不压缩画质，体积最大"),
    ],
}


# ---------------------------------------------------------------- 工具函数
def app_dir():
    return os.path.dirname(os.path.abspath(sys.executable if getattr(sys, "frozen", False) else __file__))


def bundle_dir():
    return getattr(sys, "_MEIPASS", "") or ""


def in_bundle(p):
    b = bundle_dir()
    return bool(b) and os.path.abspath(p).lower().startswith(os.path.abspath(b).lower())


def find_tools(user_dir=None):
    cands = []
    bdl = bundle_dir()
    if bdl:
        cands += [os.path.join(bdl, "ffmpeg"), bdl]
    if user_dir:
        cands.append(user_dir)
    base = app_dir()
    cands += [os.path.join(base, "ffmpeg", "bin"), os.path.join(base, "bin"), base,
              r"C:\ffmpeg\bin", r"C:\Program Files\ffmpeg\bin"]
    for d in cands:
        if not d or not os.path.isdir(d):
            continue
        ff = os.path.join(d, "ffmpeg.exe" if os.name == "nt" else "ffmpeg")
        fp = os.path.join(d, "ffprobe.exe" if os.name == "nt" else "ffprobe")
        if os.path.isfile(ff):
            return ff, (fp if os.path.isfile(fp) else None)
    return shutil.which("ffmpeg"), shutil.which("ffprobe")


def tool_ok(path):
    if not path or not os.path.isfile(path):
        return None
    try:
        r = subprocess.run([path, "-version"], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=15, creationflags=CREATE_NO_WINDOW)
        if r.returncode == 0 and r.stdout:
            return r.stdout.splitlines()[0].strip()
    except Exception:
        return None
    return None


def probe(ffprobe, path):
    info = {"dur": 0.0, "vcodec": "", "acodec": "", "w": 0, "h": 0, "fps": 0.0, "size": 0}
    try:
        info["size"] = os.path.getsize(path)
    except OSError:
        pass
    if not ffprobe:
        return info
    try:
        r = subprocess.run([ffprobe, "-v", "error", "-print_format", "json", "-show_format",
                            "-show_streams", path], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=30, creationflags=CREATE_NO_WINDOW)
        data = json.loads(r.stdout or "{}")
    except Exception:
        return info
    fmt = data.get("format") or {}
    try:
        info["dur"] = float(fmt.get("duration") or 0)
    except ValueError:
        pass
    for st in data.get("streams") or []:
        t = st.get("codec_type")
        if t == "video" and not info["vcodec"]:
            info["vcodec"] = st.get("codec_name") or ""
            info["w"] = int(st.get("width") or 0)
            info["h"] = int(st.get("height") or 0)
            try:
                n, d = (st.get("avg_frame_rate") or "0/1").split("/")
                info["fps"] = float(n) / float(d) if float(d) else 0
            except (ValueError, ZeroDivisionError):
                pass
            if not info["dur"]:
                try:
                    info["dur"] = float(st.get("duration") or 0)
                except ValueError:
                    pass
        elif t == "audio" and not info["acodec"]:
            info["acodec"] = st.get("codec_name") or ""
    return info


def parse_time(t):
    t = (t or "").strip()
    if not t:
        return None
    try:
        if ":" in t:
            p = t.split(":")
            if len(p) == 2:
                h, m, s = 0, p[0], p[1]
            elif len(p) == 3:
                h, m, s = p
            else:
                return None
            return int(h) * 3600 + int(m) * 60 + float(s)
        return float(t)
    except (ValueError, TypeError):
        return None


def ts(x):
    return "%.3f" % max(0.0, x)


def parse_clips(text, total=None):
    """把「一行一段」的文本解析成 [(起, 止), ...]
    支持 5-12 / 00:05-00:15 / 1:20.5-2:00 / 00:10-（到结尾），中英文逗号、分号都能分隔。
    """
    segs = []
    raw = (text or "").replace("；", "\n").replace(";", "\n").replace("\r", "\n")
    for line in raw.split("\n"):
        line = line.strip().replace("　", " ")
        if not line or line.startswith("#"):
            continue
        line = re.sub(r"\s+", "", line)
        parts = re.split(r"[-~—–→至到]", line, maxsplit=1)
        a = parse_time(parts[0]) if parts and parts[0] else None
        b = parse_time(parts[1]) if len(parts) > 1 and parts[1] else None
        if a is None:
            continue
        if b is None:
            b = total
        if b is None or b - a < 0.05:
            continue
        segs.append((max(0.0, a), b))
    return segs


def atempo_chain(rate):
    """atempo 单次只能 0.5~2，超出就串起来"""
    r = max(0.1, min(16.0, rate))
    out = []
    while r > 2.0:
        out.append("atempo=2.0")
        r /= 2.0
    while r < 0.5:
        out.append("atempo=0.5")
        r /= 0.5
    out.append("atempo=%.4f" % r)
    return ",".join(out)


def speed_rate(o):
    try:
        r = float(str(o.get("speed_rate", "1.5")).lower().replace("x", "").strip())
    except (ValueError, TypeError):
        r = 1.5
    return max(0.1, min(16.0, r))


def complement(segs, total):
    """挖掉这些片段，剩下要保留的部分"""
    gaps, cur = [], 0.0
    for s, e in sorted(segs):
        s, e = min(max(0.0, s), total), min(total, e)
        if s - cur > 0.05:
            gaps.append((cur, s))
        cur = max(cur, e)
    if total - cur > 0.05:
        gaps.append((cur, total))
    return gaps


def hms(x):
    x = max(0, int(round(x)))
    h, r = divmod(x, 3600)
    m, s = divmod(r, 60)
    return ("%d:%02d:%02d" % (h, m, s)) if h else ("%02d:%02d" % (m, s))


def split_args(text):
    out, buf, q = [], [], False
    for ch in text or "":
        if ch == '"':
            q = not q
        elif ch.isspace() and not q:
            if buf:
                out.append("".join(buf))
                buf = []
        else:
            buf.append(ch)
    if buf:
        out.append("".join(buf))
    return out


def qcmd(args):
    return subprocess.list2cmdline(args)


def pretty_size(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return "%.1f %s" % (n, unit) if unit != "B" else "%d B" % n
        n /= 1024.0


# ---------------------------------------------------------------- 命令构造
def head(ff, srcs, ss=None, dur=None):
    a = [ff, "-hide_banner", "-nostats", "-y", "-progress", "pipe:1"]
    if ss is not None:
        a += ["-ss", ts(ss)]
    for s in srcs:
        a += ["-i", s]
    if dur is not None:
        a += ["-t", ts(dur)]
    return a


def vc(label):
    """把界面上的中文编码器名字翻译成 ffmpeg 的编码器 id"""
    if not label:
        return "libx264"
    if label in VENC_LABEL:
        return VENC_LABEL[label]
    if label in VENC_LABEL.values():
        return label
    return "libx264"


def venc_args(venc, crf, preset):
    if venc == "copy":
        return ["-c:v", "copy"]
    if venc in ("h264_nvenc", "hevc_nvenc"):
        return ["-c:v", venc, "-rc", "vbr", "-cq", str(int(crf)), "-b:v", "0", "-preset", "p5"]
    if venc == "libvpx-vp9":
        return ["-c:v", "libvpx-vp9", "-crf", str(int(crf)), "-b:v", "0", "-row-mt", "1"]
    a = ["-c:v", venc, "-crf", str(int(crf)), "-preset", preset]
    if venc == "libx264":
        a += ["-pix_fmt", "yuv420p"]
    elif venc == "libx265":
        a += ["-pix_fmt", "yuv420p", "-tag:v", "hvc1"]
    return a


def aenc_args(fmt, abr, ar="自动", ch="自动"):
    if fmt == "copy":
        a = ["-c:a", "copy"]
    elif fmt == "wav":
        a = ["-c:a", "pcm_s16le"]
    elif fmt == "mp3":
        a = ["-c:a", "libmp3lame", "-b:a", abr]
    elif fmt == "flac":
        a = ["-c:a", "flac"]
    elif fmt in ("m4a", "aac"):
        a = ["-c:a", "aac", "-b:a", abr]
    elif fmt == "ogg":
        a = ["-c:a", "libopus", "-b:a", abr]
    else:
        a = ["-c:a", "aac", "-b:a", abr]
    if ar and ar != "自动":
        a += ["-ar", ar]
    if ch and ch != "自动":
        a += ["-ac", {"单声道": "1", "双声道": "2"}.get(ch, "2")]
    return a


def scale_filter(res_opt, custom_w=""):
    if res_opt == "保持原始":
        return []
    if res_opt == "自定义":
        w = (custom_w or "").strip()
        return ["scale=%s:-2" % w] if w.isdigit() else []
    h = re.findall(r"\d+", res_opt)
    return ["scale=-2:%s" % h[0]] if h else []


def container_guard(ext, venc):
    ext = ext.lower()
    if ext == "webm" and venc not in ("libvpx-vp9", "copy"):
        return "libvpx-vp9"
    if ext in ("mp4", "mov", "m4v", "ts") and venc == "libvpx-vp9":
        return "libx264"
    return venc


def build_steps(task, o, srcs, dst, ff, tmpdir=None):
    """返回 [(cmd, weight, cwd), ...]，支持两遍压缩这类多步任务"""
    ss = parse_time(o.get("start", ""))
    end = parse_time(o.get("end", ""))
    dur = None
    if ss is not None and end is not None and end > ss:
        dur = end - ss
    elif ss is None and end is not None:
        dur = end
    extra = split_args(o.get("extra", ""))
    cwd = tmpdir
    steps = []

    if task == "convert":
        ext = o.get("ext", "mp4").lower()
        venc = container_guard(ext, vc(o.get("venc")))
        vf = scale_filter(o.get("res", "保持原始"), o.get("res_w", ""))
        if o.get("fps", "保持原始") != "保持原始":
            vf.append("fps=%s" % o["fps"])
        a = head(ff, srcs, ss, dur)
        if vf:
            a += ["-vf", ",".join(vf)]
        a += venc_args(venc, o.get("crf", 23), o.get("preset", "medium"))
        an = o.get("aenc", "自动（跟随格式）")
        if an == "无音频":
            a += ["-an"]
        elif an == "复制原音轨":
            a += ["-c:a", "copy"]
        else:
            a += ["-c:a", {"mp4": "aac", "mov": "aac", "mkv": "aac", "ts": "aac", "webm": "libopus",
                           "avi": "libmp3lame", "gif": "aac"}.get(ext, "aac"), "-b:a", o.get("abr", "192k")]
        steps.append((a + extra + [dst], 1, cwd))
        return steps

    if task == "compress":
        mode = o.get("cmode", "按画质")
        vf = scale_filter(o.get("res", "保持原始"))
        base = head(ff, srcs, ss, dur)
        if vf:
            base += ["-vf", ",".join(vf)]
        if mode == "按目标体积":
            try:
                target = float(o.get("target_mb", "0") or 0)
            except ValueError:
                target = 0
            total_dur = 0.0
            if o.get("_durs"):
                total_dur = sum(o["_durs"])
            if target > 0 and total_dur > 0:
                audio_k = int(str(o.get("abr", "128k")).rstrip("k") or 128)
                vk = max(120, int(target * 8192 / total_dur) - audio_k)
                p1 = base + ["-an", "-c:v", "libx264", "-b:v", "%dk" % vk, "-preset", o.get("preset", "medium"),
                             "-pass", "1", "-passlogfile", os.path.join(cwd or ".", "ffpass"),
                             "-f", "null", "NUL" if os.name == "nt" else "-"]
                p2 = base + ["-c:v", "libx264", "-b:v", "%dk" % vk, "-preset", o.get("preset", "medium"),
                             "-pass", "2", "-passlogfile", os.path.join(cwd or ".", "ffpass"),
                             "-c:a", "aac", "-b:a", o.get("abr", "128k")]
                steps.append((p1, 0, cwd))
                steps.append((p2 + extra + [dst], 1, cwd))
                return steps
        a = base + venc_args(vc(o.get("venc")), o.get("crf", 26), o.get("preset", "medium"))
        a += ["-c:a", "aac", "-b:a", o.get("abr", "128k")]
        steps.append((a + extra + [dst], 1, cwd))
        return steps

    if task == "trim":
        a = head(ff, srcs, ss, dur)
        if o.get("copy_mode"):
            a += ["-c", "copy", "-avoid_negative_ts", "make_zero"]
        else:
            a += venc_args(vc(o.get("venc")), o.get("crf", 20), o.get("preset", "medium"))
            a += ["-c:a", "aac", "-b:a", o.get("abr", "192k")]
        steps.append((a + extra + [dst], 1, cwd))
        return steps

    if task == "split":
        ext = os.path.splitext(dst)[1].lstrip(".") or "mp4"
        pattern = "%s_%%03d.%s" % (os.path.splitext(dst)[0], ext)
        mode = o.get("smode", "每段时长")
        if mode == "每段时长":
            try:
                seg = float(o.get("seg_len", "60") or 60)
            except ValueError:
                seg = 60
        else:
            try:
                n = max(2, int(o.get("seg_num", "2") or 2))
            except ValueError:
                n = 2
            seg = max(1.0, (o.get("_dur") or 60) / n)
        a = head(ff, srcs)
        if o.get("copy_mode"):
            a += ["-c", "copy"]
        else:
            a += venc_args(vc(o.get("venc")), o.get("crf", 20), o.get("preset", "medium"))
            a += ["-c:a", "aac", "-b:a", "192k",
                  "-force_key_frames", "expr:gte(t,n_forced*%.3f)" % seg]
        a += ["-f", "segment", "-segment_time", "%.3f" % seg, "-reset_timestamps", "1", pattern]
        steps.append((a + extra, 1, cwd))
        return steps

    if task == "stack":
        if len(srcs) < 2:
            raise ValueError("双画面拼接要刚好两个视频（现在 %d 个）" % len(srcs))
        info = o.get("_info") or []
        size = (o.get("stack_size") or "").strip()
        vertical = o.get("stack_dir") == "上下叠放"

        def _even(n):
            n = int(n)
            return n - 1 if n % 2 else n

        if size.isdigit():
            th = _even(size)
        else:                                  # 自动：取两者较小的那个高
            hs = [i.get("h") or 0 for i in info[:2]]
            hs = [x for x in hs if x]
            th = _even(min(hs)) if hs else 720

        def panel(i):
            """每格统一到 th 高；上下叠放要等宽，宽不够的用黑边补中间。"""
            if i < len(info) and info[i].get("w") and info[i].get("h"):
                return _even(round(th * info[i]["w"] / info[i]["h"]))
            return _even(round(th * 16 / 9))

        if vertical:
            tw = max(panel(0), panel(1))
            def sc(i):
                return ("scale=-2:%d,pad=%d:%d:(ow-iw)/2:0:color=black,setsar=1,format=yuv420p"
                        % (th, tw, th))
        else:
            def sc(i):
                return "scale=-2:%d,setsar=1,format=yuv420p" % th
        filt = ("[0:v]%s[a];[1:v]%s[b];"
                "[a][b]%s=inputs=2[v]" % (sc(0), sc(1), "vstack" if vertical else "hstack"))

        a = head(ff, srcs)
        mode = o.get("stack_audio", "两路混音")
        have = [bool((info[i].get("acodec")) if i < len(info) else False) for i in (0, 1)]
        amap = None
        if mode == "不要声音":
            a += ["-filter_complex", filt, "-map", "[v]", "-an"]
        elif mode == "只用第一个的声音" or not (have[0] and have[1]):
            a += ["-filter_complex", filt, "-map", "[v]"]
            pick = "0:a" if have[0] or not have[1] else "1:a"
            a += ["-map", pick + "?", "-c:a", "aac", "-b:a", o.get("abr", "192k")]
        else:
            filt += ";[0:a][1:a]amix=inputs=2:duration=first:normalize=0[aud]"
            a += ["-filter_complex", filt, "-map", "[v]", "-map", "[aud]",
                  "-c:a", "aac", "-b:a", o.get("abr", "192k")]
        a += venc_args(vc(o.get("venc")), o.get("crf", 20), o.get("preset", "medium"))
        a += ["-shortest", "-movflags", "+faststart"]
        steps.append((a + extra + [dst], 1, cwd))
        return steps

    if task == "merge":
        fast = o.get("mmode", "快速合并（同编码，不重编码）") != "兼容合并（重新编码）"
        if fast:
            ext = os.path.splitext(dst)[1].lstrip(".").lower()
            listfile = os.path.join(cwd or os.path.dirname(dst), "concat_list.txt")
            with open(listfile, "w", encoding="utf-8") as fh:
                for s in srcs:
                    fh.write("file '%s'\n" % s.replace("\\", "/").replace("'", "'\\''"))
            a = [ff, "-hide_banner", "-nostats", "-y", "-progress", "pipe:1",
                 "-f", "concat", "-safe", "0", "-i", "concat_list.txt", "-c", "copy"]
            if ext in ("mp4", "mov", "m4v"):
                a += ["-movflags", "+faststart"]
            steps.append((a + extra + [dst], 1, cwd))
        else:
            a = head(ff, srcs)
            n = len(srcs)
            filt = "".join("[%d:v]" % i for i in range(n)) + "concat=n=%d:v=1:a=0[v]" % n
            a += ["-filter_complex", filt, "-map", "[v]"]
            a += venc_args(vc(o.get("venc")), o.get("crf", 20), o.get("preset", "medium"))
            steps.append((a + extra + [dst], 1, cwd))
        return steps

    if task == "adjust":
        vf = []
        sw, sh = (o.get("scale_w", "") or "").strip(), (o.get("scale_h", "") or "").strip()
        if sw.isdigit() or sh.isdigit():
            wv = sw if sw.isdigit() else "-2"
            hv = sh if sh.isdigit() else "-2"
            vf.append("scale=%s:%s" % (wv, hv))
        crop = o.get("crop", "")
        m = re.match(r"^\s*(\d+)\s*[x×,:]\s*(\d+)\s*$", crop or "")
        if m:
            vf.append("crop=%s:%s" % (m.group(1), m.group(2)))
        rot = {"顺时针 90°": "transpose=1", "逆时针 90°": "transpose=2", "旋转 180°": "transpose=1,transpose=1",
               "水平翻转": "hflip[o];[o]vflip", "垂直翻转": "vflip"}.get(o.get("rotate", "不旋转"))
        if rot:
            vf.append(rot)
        if (o.get("fps") or "").strip() and o.get("fps") != "保持原始":
            vf.append("fps=%s" % o["fps"])
        a = head(ff, srcs, ss, dur)
        if vf:
            a += ["-vf", ",".join(vf)]
        a += venc_args(container_guard(os.path.splitext(dst)[1].lstrip("."), vc(o.get("venc"))),
                       o.get("crf", 20), o.get("preset", "medium"))
        if o.get("mute"):
            a += ["-an"]
        else:
            a += ["-c:a", "aac", "-b:a", o.get("abr", "192k")]
            vol = (o.get("volume") or "").strip()
            try:
                float(vol)
                a += ["-af", "volume=%s" % vol]
            except ValueError:
                pass
        steps.append((a + extra + [dst], 1, cwd))
        return steps

    if task == "watermark":
        pos = o.get("pos", "右下")
        if o.get("wm_type", "文字") == "文字":
            fs = o.get("wm_size", "32")
            fs = fs if str(fs).isdigit() else "32"
            color = o.get("wm_color", "白色")
            cmap = {"白色": "white", "黑色": "black", "黄色": "#FFD400", "红色": "#FF3B30", "灰色": "#B0B0B0"}
            alpha = o.get("wm_alpha", "0.85")
            try:
                float(alpha)
            except ValueError:
                alpha = "0.85"
            xy = {
                "左上": ("24", "24"), "上中": ("(w-tw)/2", "24"), "右上": ("w-tw-24", "24"),
                "左中": ("24", "(h-th)/2"), "居中": ("(w-tw)/2", "(h-th)/2"), "右中": ("w-tw-24", "(h-th)/2"),
                "左下": ("24", "h-th-24"), "下中": ("(w-tw)/2", "h-th-24"), "右下": ("w-tw-24", "h-th-24"),
            }[pos]
            style = ("drawtext=fontfile=font.ttf:textfile=wm.txt:fontsize=%s:fontcolor=%s@%s:"
                     "x=%s:y=%s:shadowcolor=black@0.45:shadowx=2:shadowy=2" %
                     (fs, cmap.get(color, "white"), alpha, xy[0], xy[1]))
            a = head(ff, srcs, ss, dur)
            a += ["-vf", style]
            a += venc_args(vc(o.get("venc")), o.get("crf", 20), o.get("preset", "medium"))
            a += ["-c:a", "copy"]
            steps.append((a + extra + [dst], 1, cwd))
        else:
            scale = o.get("wm_scale", "20")
            scale = scale if str(scale).isdigit() else "20"
            alpha = o.get("wm_alpha", "0.85")
            try:
                float(alpha)
            except ValueError:
                alpha = "0.85"
            xy = {
                "左上": ("24", "24"), "上中": ("(W-w)/2", "24"), "右上": ("W-w-24", "24"),
                "左中": ("24", "(H-h)/2"), "居中": ("(W-w)/2", "(H-h)/2"), "右中": ("W-w-24", "(H-h)/2"),
                "左下": ("24", "H-h-24"), "下中": ("(W-w)/2", "H-h-24"), "右下": ("W-w-24", "H-h-24"),
            }[pos]
            fc = ("[1:v]scale=iw*%s/100:-1,format=rgba,colorchannelmixer=aa=%s[wm];"
                  "[0:v][wm]overlay=%s:%s" % (scale, alpha, xy[0], xy[1]))
            a = head(ff, [srcs[0], o["wm_image"]], ss, dur)
            a += ["-filter_complex", fc]
            a += venc_args(vc(o.get("venc")), o.get("crf", 20), o.get("preset", "medium"))
            a += ["-c:a", "copy"]
            steps.append((a + extra + [dst], 1, cwd))
        return steps

    if task == "subtitle":
        size = (o.get("sub_size") or "22").strip()
        size = size if size.isdigit() else "22"
        outline = (o.get("sub_outline") or "2").strip()
        outline = outline if outline.isdigit() else "2"
        align = {"底部": 2, "居中": 5, "顶部": 8}.get(o.get("sub_pos", "底部"), 2)
        style = "FontSize=%s,Outline=%s,Shadow=0,Alignment=%d,MarginV=28" % (size, outline, align)
        a = head(ff, srcs, ss, dur)
        a += ["-vf", "subtitles=sub.%s:force_style='%s'" % (o.get("sub_ext", "srt"), style)]
        a += venc_args(vc(o.get("venc")), o.get("crf", 20), o.get("preset", "medium"))
        a += ["-c:a", "copy"]
        steps.append((a + extra + [dst], 1, cwd))
        return steps

    if task == "gif":
        a = head(ff, srcs, ss, dur)
        vf = ("fps=%s,scale=%s:-1:flags=lanczos,split[s0][s1];[s0]palettegen=stats_mode=diff[p];"
              "[s1][p]paletteuse=dither=bayer:bayer_scale=5:diff_mode=rectangle" %
              (o.get("gif_fps", "12"), o.get("gif_w", "480")))
        a += ["-filter_complex", vf, "-loop", "0"]
        steps.append((a + extra + [dst], 1, cwd))
        return steps

    if task == "audio":
        fmt = o.get("afmt", "mp3")
        a = head(ff, srcs, ss, dur)
        a += ["-vn"] + aenc_args(fmt, o.get("abr", "192k"), o.get("ar", "自动"), o.get("ch", "自动"))
        steps.append((a + extra + [dst], 1, cwd))
        return steps

    if task == "amerge":
        fmt = o.get("afmt", "mp3")
        a = head(ff, srcs)
        n = len(srcs)
        filt = "".join("[%d:a]" % i for i in range(n)) + "concat=n=%d:v=0:a=1[a]" % n
        a += ["-filter_complex", filt, "-map", "[a]"]
        a += aenc_args(fmt, o.get("abr", "192k"), o.get("ar", "自动"), o.get("ch", "自动"))
        steps.append((a + extra + [dst], 1, cwd))
        return steps

    if task == "image":
        a = head(ff, srcs)
        vf = []
        w = (o.get("img_w", "") or "").strip()
        if w.isdigit():
            vf.append("scale=%s:-2" % w)
        if vf:
            a += ["-vf", ",".join(vf)]
        fmt = o.get("ifmt", "jpg").lower()
        if fmt in ("jpg", "jpeg"):
            q = (o.get("img_q", "3") or "3").strip()
            a += ["-q:v", q if q.isdigit() else "3"]
        a += ["-frames:v", "1"]
        steps.append((a + extra + [dst], 1, cwd))
        return steps

    if task == "clips":
        total = o.get("_dur") or None
        segs = parse_clips(o.get("clips", ""), total)
        if not segs:
            if (o.get("clips") or "").strip() and total:
                raise ValueError("这些片段都超出了视频时长（本片 %.1f 秒），检查一下时间" % total)
            raise ValueError("片段列表是空的，一行一段，例如 00:05-00:15")
        if o.get("clip_mode") == "挖掉片段":
            if not total:
                raise ValueError("挖掉模式要先知道视频时长，探测失败时改用「保留片段」")
            segs = complement(segs, total)
            if not segs:
                raise ValueError("挖掉这些片段后什么都不剩了")
        has_a = bool(o.get("_has_audio"))
        parts, pairs = [], []
        for i, (s, e) in enumerate(segs):
            parts.append("[0:v]trim=start=%s:end=%s,setpts=PTS-STARTPTS[v%d]" % (ts(s), ts(e), i))
            if has_a:
                parts.append("[0:a]atrim=start=%s:end=%s,asetpts=PTS-STARTPTS[a%d]" % (ts(s), ts(e), i))
                pairs.append("[v%d][a%d]" % (i, i))
            else:
                pairs.append("[v%d]" % i)
        filt = ";".join(parts) + ";" + "".join(pairs) + "concat=n=%d:v=1:a=%d" % (len(segs), 1 if has_a else 0)
        filt += "[v][a]" if has_a else "[v]"
        a = head(ff, [srcs[0]])
        a += ["-filter_complex", filt, "-map", "[v]"]
        if has_a:
            a += ["-map", "[a]"]
        a += venc_args(vc(o.get("venc")), o.get("crf", 20), o.get("preset", "medium"))
        if has_a:
            a += ["-c:a", "aac", "-b:a", o.get("abr", "192k")]
        steps.append((a + extra + [dst], 1, cwd))
        return steps

    if task == "speed":
        r = speed_rate(o)
        keep = o.get("pitch_keep", "保持原音调（推荐）").startswith("保持")
        has_a = bool(o.get("_has_audio")) and not o.get("mute")
        a = head(ff, [srcs[0]])
        a += ["-vf", "setpts=(PTS/%.6f)" % r]
        if has_a:
            af = atempo_chain(r) if keep else "aresample=48000,asetrate=48000*%.4f,aresample=48000" % r
            a += ["-af", af]
        a += venc_args(vc(o.get("venc")), o.get("crf", 20), o.get("preset", "medium"))
        if has_a:
            a += ["-c:a", "aac", "-b:a", o.get("abr", "192k")]
        else:
            a += ["-an"]
        steps.append((a + extra + [dst], 1, cwd))
        return steps

    if task == "mixbgm":
        bgm = (o.get("bgm") or "").strip()
        if not bgm or not os.path.isfile(bgm):
            raise ValueError("还没选背景音乐文件（mp3 / m4a / wav 都行）")
        try:
            bv = float(o.get("bgm_vol", "50") or 50) / 100.0
        except ValueError:
            bv = 0.5
        try:
            ov = float(o.get("orig_vol", "100") or 100) / 100.0
        except ValueError:
            ov = 1.0
        try:
            fo = float(o.get("fade_out", "2") or 0)
        except ValueError:
            fo = 0.0
        total = o.get("_dur") or 0
        bchain = ["volume=%.3f" % bv]
        if fo > 0.2 and total > fo:
            bchain.append("afade=t=out:st=%.2f:d=%.2f" % (total - fo, fo))
        a = [ff, "-hide_banner", "-nostats", "-y", "-progress", "pipe:1", "-i", srcs[0]]
        if o.get("bgm_loop"):
            a += ["-stream_loop", "-1"]
        a += ["-i", bgm]
        if o.get("_has_audio"):
            fc = ("[0:a]volume=%.3f[oa];[1:a]%s[ba];"
                  "[oa][ba]amix=inputs=2:duration=first:normalize=0[a]" % (ov, ",".join(bchain)))
            a += ["-filter_complex", fc, "-map", "0:v", "-map", "[a]"]
        else:
            a += ["-af", ",".join(bchain), "-map", "0:v", "-map", "1:a", "-shortest"]
        if o.get("vcopy", True):
            a += ["-c:v", "copy"]
        else:
            a += venc_args(vc(o.get("venc")), o.get("crf", 20), o.get("preset", "medium"))
        a += ["-c:a", "aac", "-b:a", o.get("abr", "192k")]
        if dst.lower().endswith((".mp4", ".mov", ".m4v")):
            a += ["-movflags", "+faststart"]
        steps.append((a + extra + [dst], 1, cwd))
        return steps

    # 兜底
    a = head(ff, srcs)
    steps.append((a + extra + [dst], 1, cwd))
    return steps


# ---------------------------------------------------------------- 自绘控件
def round_rect(cv, x1, y1, x2, y2, r, **kw):
    pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2, x2 - r, y2,
           x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
    return cv.create_polygon(pts, smooth=True, **kw)


class RButton(tk.Canvas):
    """圆角按钮"""

    def __init__(self, master, text, command=None, kind="primary", w=132, h=38, bg=None, fs=10):
        bg = bg or master["bg"]
        super().__init__(master, width=w, height=h, bg=bg, highlightthickness=0, bd=0)
        self.text, self.command, self.kind = text, command, kind
        self.bw, self.bh = w, h
        self._enabled = True
        self._draw(False)
        self.bind("<Enter>", lambda e: self._draw(True))
        self.bind("<Leave>", lambda e: self._draw(False))
        self.bind("<Button-1>", self._click)
        self.configure(cursor="hand2")

    def _draw(self, hover):
        self.delete("all")
        if not self._enabled:
            fill, fg = "#EDF0F6", C["faint"]
        elif self.kind == "primary":
            fill = C["accent_dark"] if hover else C["accent"]
            fg = "#FFFFFF"
        elif self.kind == "danger":
            fill = "#F8E7E7" if not hover else "#F2D6D6"
            fg = C["danger"]
        else:
            fill = "#E9EEFB" if hover else "#FFFFFF"
            fg = C["accent"] if hover else C["text"]
        outline = "" if self.kind == "primary" else C["border"]
        round_rect(self, 1, 1, self.bw - 1, self.bh - 1, 9, fill=fill, outline=outline)
        self.create_text(self.bw / 2, self.bh / 2, text=self.text, fill=fg,
                         font=(F, 10, "bold" if self.kind == "primary" else "normal"))

    def _click(self, _e):
        if self._enabled and self.command:
            self.command()

    def set_enabled(self, on):
        self._enabled = bool(on)
        self._draw(False)


class Card(tk.Frame):
    def __init__(self, master, title=None, pad=16):
        super().__init__(master, bg=C["card"], highlightbackground=C["border"],
                         highlightthickness=1, bd=0)
        self.body = self
        if title:
            head = tk.Frame(self, bg=C["card"])
            head.pack(fill="x", padx=pad, pady=(pad, 0))
            tk.Label(head, text=title, bg=C["card"], fg=C["text"],
                     font=(F, 11, "bold")).pack(side="left")
            self.head = head
            self.inner = tk.Frame(self, bg=C["card"])
            self.inner.pack(fill="both", expand=True, padx=pad, pady=(10, pad))
        else:
            self.inner = self


# ---------------------------------------------------------------- 原生拖放
DROP_QUEUE = []          # 窗口过程只往这里塞路径，不碰 Tk，避免重入死锁


def enable_drop(root, callback):
    """给窗口挂上 Windows 原生拖放（WM_DROPFILES），纯 ctypes，不依赖第三方库。

    注意：窗口过程运行在 Tk 的消息循环内部，绝不能在里面调用 tkinter API
    （root.after 之类会重入 Tcl 造成死锁），所以这里只把路径塞进 DROP_QUEUE，
    由 App 自己的定时器取走再调 callback。
    """
    if os.name != "nt":
        return False
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        shell32 = ctypes.WinDLL("shell32", use_last_error=True)

        hwnd = user32.GetParent(root.winfo_id()) or root.winfo_id()
        shell32.DragAcceptFiles(wintypes.HWND(hwnd), True)

        WM_DROPFILES = 0x0233
        GWL_WNDPROC = -4
        if ctypes.sizeof(ctypes.c_void_p) == 8:
            get_long, set_long = user32.GetWindowLongPtrW, user32.SetWindowLongPtrW
        else:
            get_long, set_long = user32.GetWindowLongW, user32.SetWindowLongW
        get_long.restype = ctypes.c_void_p
        get_long.argtypes = [wintypes.HWND, ctypes.c_int]
        set_long.restype = ctypes.c_void_p
        set_long.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p]
        user32.CallWindowProcW.restype = ctypes.c_void_p
        user32.CallWindowProcW.argtypes = [ctypes.c_void_p, wintypes.HWND, wintypes.UINT,
                                           ctypes.c_void_p, ctypes.c_void_p]
        shell32.DragQueryFileW.restype = wintypes.UINT
        shell32.DragQueryFileW.argtypes = [wintypes.HANDLE, wintypes.UINT,
                                          wintypes.LPWSTR, wintypes.UINT]
        shell32.DragFinish.argtypes = [wintypes.HANDLE]

        old_proc = get_long(wintypes.HWND(hwnd), GWL_WNDPROC)
        WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_void_p, wintypes.HWND, wintypes.UINT,
                                     ctypes.c_void_p, ctypes.c_void_p)

        def wnd_proc(h, msg, wparam, lparam):
            if msg == WM_DROPFILES:
                try:
                    n = shell32.DragQueryFileW(wparam, 0xFFFFFFFF, None, 0)
                    got = []
                    for i in range(n):
                        ln = shell32.DragQueryFileW(wparam, i, None, 0)
                        buf = ctypes.create_unicode_buffer(ln + 1)
                        shell32.DragQueryFileW(wparam, i, buf, ln + 1)
                        if buf.value:
                            got.append(buf.value)
                    shell32.DragFinish(wparam)
                    DROP_QUEUE.extend(got)
                except Exception:
                    pass
                return 0
            return user32.CallWindowProcW(old_proc, h, msg, wparam, lparam)

        proc = WNDPROC(wnd_proc)
        set_long(wintypes.HWND(hwnd), GWL_WNDPROC, ctypes.cast(proc, ctypes.c_void_p))
        root._drop_proc = proc          # 持有引用，防止回调被回收
        root._drop_old = old_proc
        return True
    except Exception:
        return False


# ---------------------------------------------------------------- 主程序
class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("%s v%s" % (APP_NAME, APP_VER))
        self.geometry("1220x%d" % max(700, min(940, self.winfo_screenheight() - 50)))
        self.minsize(1080, 700)
        self.configure(bg=C["bg"])

        self.files = []
        self.q = queue.Queue()
        self.proc = None
        self.cancel_flag = threading.Event()
        self.running = False
        self.jobs = []
        self.total_w = 0.0
        self.done_w = 0.0
        self.cur_w = 1.0
        self.pass_count = 0
        self.job_t0 = 0.0
        self.ffmpeg = None
        self.ffprobe = None
        self.cur_task = "convert"
        self.sidebar_rows = {}
        self.pblocks = {}          # 每个任务的参数块（建一次，来回切换只 pack/forget）
        self.pheight = {}          # 每个参数块的高度，量一次就缓存
        self.prows = {}            # 每个任务的预设按钮行
        self._clip_boxes = {}      # 片段列表 Text 控件
        self._pc = None            # 当前正在往里塞控件的参数块
        self._cfg_busy = False
        self._pc_busy = False
        self._preview_job = 0
        self._fit_job = 0
        self._last_cmd = ""

        self._vars()
        self._style()
        self._load_config()
        self._layout()
        self._detect(True)
        self.select_task(self.cur_task)
        self._drop_ready = enable_drop(self, self._drop_paths)
        self._drain_next = self.after(150, self._drain_drops)
        self._poll_next = self.after(200, self._poll)

    # ---------------- 变量
    def _vars(self):
        v = {}
        bools = set()

        def add(k, d):
            v[k] = tk.StringVar(value=d)

        def addb(k, d):
            v[k] = tk.BooleanVar(value=d)
            bools.add(k)
        add("ffdir", "")
        add("ext", "mp4")
        add("venc", "H.264（兼容性最好）")
        add("crf", "22")
        add("preset", "medium")
        add("res", "保持原始")
        add("res_w", "")
        add("fps", "保持原始")
        add("aenc", "自动（跟随格式）")
        add("abr", "192k")
        add("cmode", "按画质")
        add("target_mb", "")
        add("start", "")
        add("end", "")
        addb("copy_mode", False)
        add("smode", "每段时长")
        add("seg_len", "60")
        add("seg_num", "3")
        add("mmode", "快速合并（同编码，不重编码）")
        add("scale_w", "")
        add("scale_h", "")
        add("crop", "")
        add("rotate", "不旋转")
        add("stack_dir", "左右并排")
        add("stack_size", "自动（取两者较小）")
        add("stack_audio", "两路混音")
        addb("mute", False)
        add("volume", "")
        add("wm_type", "文字")
        add("wm_text", "ffmpeg 工具箱")
        add("wm_size", "32")
        add("wm_color", "白色")
        add("wm_alpha", "0.85")
        add("wm_image", "")
        add("wm_scale", "20")
        add("pos", "右下")
        add("sub_path", "")
        add("sub_size", "22")
        add("sub_outline", "2")
        add("sub_pos", "底部")
        add("gif_fps", "12")
        add("gif_w", "480")
        add("afmt", "mp3")
        add("ar", "自动")
        add("ch", "自动")
        add("ifmt", "jpg")
        add("img_w", "")
        add("img_q", "3")
        # 剪辑
        add("clip_mode", "保留片段")
        add("clips", "")
        add("speed_rate", "1.5x")
        add("pitch_keep", "保持原音调（推荐）")
        add("bgm", "")
        add("bgm_vol", "50")
        add("orig_vol", "100")
        addb("bgm_loop", True)
        add("fade_out", "2")
        addb("vcopy", True)
        add("extra", "")
        add("out_dir", "")
        add("suffix", "")
        add("policy", "自动改名")
        add("status", "就绪")
        add("prog", "0%")
        add("ffchip", "正在检测 ffmpeg…")
        self.v = v
        self.bools = bools

    def _style(self):
        st = ttk.Style(self)
        try:
            st.theme_use("clam")
        except tk.TclError:
            pass
        st.configure(".", font=(F, 10), background=C["bg"])
        st.configure("TCombobox", fieldbackground=C["card"], background=C["card"],
                     bordercolor=C["border"], arrowcolor=C["muted"], padding=5,
                     lightcolor=C["card"], darkcolor=C["card"], relief="flat")
        st.map("TCombobox",
               fieldbackground=[("readonly", C["card"]), ("disabled", "#F2F4F8")],
               bordercolor=[("focus", C["accent"]), ("hover", "#C9D2E6")],
               selectbackground=[("readonly", C["card"])],
               selectforeground=[("readonly", C["text"])])
        st.configure("TEntry", fieldbackground=C["card"], bordercolor=C["border"],
                     padding=5, relief="flat", lightcolor=C["card"], darkcolor=C["card"])
        st.map("TEntry", bordercolor=[("focus", C["accent"])])
        st.configure("TCheckbutton", background=C["card"], foreground=C["text"], font=(F, 9))
        st.map("TCheckbutton", background=[("active", C["card"])])
        st.configure("Accent.Horizontal.TProgressbar", troughcolor="#E4E9F2", background=C["accent"],
                     thickness=8, borderwidth=0, lightcolor=C["accent"], darkcolor=C["accent"])
        st.configure("Treeview", background=C["card"], fieldbackground=C["card"], borderwidth=0,
                     rowheight=26, font=(F, 9))
        st.configure("Treeview.Heading", background="#F7F9FC", foreground=C["muted"],
                     font=(F, 9), relief="flat", borderwidth=0)
        st.map("Treeview", background=[("selected", C["accent_soft"])],
               foreground=[("selected", C["text"])])
        st.layout("Treeview", [("Treeview.treearea", {"sticky": "nswe"})])

    # ---------------- 布局
    def _layout(self):
        shell = tk.Frame(self, bg=C["bg"])
        shell.pack(fill="both", expand=True)

        # 侧边栏
        side = tk.Frame(shell, bg=C["sidebar"], width=214)
        side.pack(side="left", fill="y")
        side.pack_propagate(False)
        brand = tk.Frame(side, bg=C["sidebar"])
        brand.pack(fill="x", padx=20, pady=(22, 6))
        tk.Label(brand, text="FFmpeg", bg=C["sidebar"], fg=C["accent"],
                 font=(F, 15, "bold")).pack(anchor="w")
        tk.Label(brand, text="工具箱  v%s" % APP_VER, bg=C["sidebar"], fg=C["faint"],
                 font=(F, 9)).pack(anchor="w")

        nav = tk.Frame(side, bg=C["sidebar"])
        nav.pack(fill="both", expand=True, padx=10, pady=(12, 0))
        for cat, items in CATS:
            tk.Label(nav, text=cat, bg=C["sidebar"], fg=C["faint"], font=(F, 9)).pack(
                anchor="w", padx=12, pady=(6, 2))
            for key, name, _desc, _exts in items:
                row = tk.Frame(nav, bg=C["sidebar"], height=29, cursor="hand2")
                row.pack(fill="x")
                row.pack_propagate(False)
                bar = tk.Frame(row, bg=C["sidebar"], width=3)
                bar.pack(side="left", fill="y")
                lbl = tk.Label(row, text=name, bg=C["sidebar"], fg=C["text"], font=(F, 10), anchor="w")
                lbl.pack(side="left", fill="both", expand=True, padx=(12, 0))
                for w in (row, lbl):
                    w.bind("<Button-1>", lambda e, k=key: self.select_task(k))
                    w.bind("<Enter>", lambda e, r=row, k=key: self._hover(r, k, True))
                    w.bind("<Leave>", lambda e, r=row, k=key: self._hover(r, k, False))
                self.sidebar_rows[key] = (row, bar, lbl)

        foot = tk.Frame(side, bg=C["sidebar"])
        foot.pack(fill="x", padx=14, pady=14)
        self.chip = tk.Label(foot, textvariable=self.v["ffchip"], bg="#F2F5FA", fg=C["muted"],
                             font=(F, 8), anchor="w", justify="left", wraplength=170, padx=8, pady=6)
        self.chip.pack(fill="x")
        tk.Button(foot, text="更换 ffmpeg 路径", command=self.pick_ffmpeg, bg=C["sidebar"],
                  fg=C["accent"], font=(F, 8), bd=0, cursor="hand2",
                  activebackground=C["sidebar"]).pack(anchor="w", pady=(6, 0))

        # 右侧主区
        main = tk.Frame(shell, bg=C["bg"])
        main.pack(side="left", fill="both", expand=True, padx=(22, 22), pady=(14, 12))
        main.columnconfigure(0, weight=1)
        main.rowconfigure(1, weight=1, minsize=152)

        # 标题行
        headrow = tk.Frame(main, bg=C["bg"])
        headrow.grid(row=0, column=0, sticky="we")
        self.lbl_title = tk.Label(headrow, text="", bg=C["bg"], fg=C["text"], font=(F, 17, "bold"))
        self.lbl_title.pack(side="left")
        self.lbl_desc = tk.Label(headrow, text="", bg=C["bg"], fg=C["muted"], font=(F, 9))
        self.lbl_desc.pack(side="left", padx=(12, 0), pady=(6, 0))

        # 文件卡
        fcard = Card(main, "文件", pad=14)
        fcard.grid(row=1, column=0, sticky="nsew", pady=(14, 12))
        top = tk.Frame(fcard.inner, bg=C["card"])
        top.pack(fill="x")
        RButton(top, "＋ 添加文件", self.add_files, kind="ghost", w=112, h=32, bg=C["card"]).pack(side="left")
        RButton(top, "添加文件夹", self.add_folder, kind="ghost", w=104, h=32, bg=C["card"]).pack(side="left", padx=6)
        RButton(top, "移除", self.remove_sel, kind="ghost", w=66, h=32, bg=C["card"]).pack(side="left")
        RButton(top, "清空", self.clear, kind="ghost", w=66, h=32, bg=C["card"]).pack(side="left", padx=6)
        self.btn_up = RButton(top, "↑", self.move_up, kind="ghost", w=34, h=32, bg=C["card"])
        self.btn_down = RButton(top, "↓", self.move_down, kind="ghost", w=34, h=32, bg=C["card"])
        self.btn_down.pack(side="right")
        self.btn_up.pack(side="right", padx=(0, 4))

        wrap = tk.Frame(fcard.inner, bg=C["card"])
        wrap.pack(fill="both", expand=True, pady=(10, 0))
        self.tree = ttk.Treeview(wrap, columns=("info", "status"), show="tree headings", height=4)
        self.tree.heading("#0", text="文件名", anchor="w")
        self.tree.heading("info", text="信息")
        self.tree.heading("status", text="状态")
        self.tree.column("#0", width=380)
        self.tree.column("info", width=150, anchor="w")
        self.tree.column("status", width=150, anchor="center")
        self.tree.pack(side="left", fill="both", expand=True)
        sb = ttk.Scrollbar(wrap, orient="vertical", command=self.tree.yview)
        sb.pack(side="left", fill="y")
        self.tree.configure(yscrollcommand=sb.set)

        # 空列表提示（拖拽提示），有文件时隐藏
        self.hint = tk.Label(wrap, bg=C["card"], fg=C["faint"], justify="center",
                             font=(F, 10), text="把视频 / 音频 / 图片拖到这里\n也可以点上面的“＋ 添加文件”")
        self.hint.place(relx=0.5, rely=0.5, anchor="center")

        # 参数卡（可滚动）
        pcard = Card(main, "参数", pad=16)
        pcard.grid(row=2, column=0, sticky="we")
        # 预设按钮放在「参数」标题右边，不额外占高度
        self.prow = tk.Frame(pcard.head, bg=C["card"])
        self.prow.pack(side="left", padx=(20, 0))
        canvas = tk.Canvas(pcard.inner, bg=C["card"], highlightthickness=0, bd=0)
        vs = ttk.Scrollbar(pcard.inner, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=vs.set)
        canvas.pack(side="left", fill="both", expand=True)
        vs.pack(side="right", fill="y")
        self.pvs = vs
        self.pform = tk.Frame(canvas, bg=C["card"])
        self._win = canvas.create_window((0, 0), window=self.pform, anchor="nw")
        self.pcanvas = canvas

        def _cfg(_e=None):
            # 只在宽度 / 内容高度真的变了才动 canvas，避免 Configure 自我触发死循环
            if self._cfg_busy:
                return
            self._cfg_busy = True
            try:
                cw = canvas.winfo_width()
                if cw != getattr(canvas, "_lastw", -1):
                    canvas._lastw = cw
                    canvas.itemconfigure(self._win, width=cw)
                bb = canvas.bbox("all")
                if bb and bb != getattr(canvas, "_lastbb", None):
                    canvas._lastbb = bb
                    canvas.configure(scrollregion=bb)
                    self._fit_param_area(bb[3] - bb[1])   # 内容真做出来了再校正一次高度
            finally:
                self._cfg_busy = False
        self.pform.bind("<Configure>", _cfg)
        canvas.bind("<Configure>", _cfg)
        canvas.bind_all("<MouseWheel>", self._wheel)

        # 底部操作条
        bottom = tk.Frame(main, bg=C["bg"])
        bottom.grid(row=3, column=0, sticky="we", pady=(12, 0))
        bar = Card(bottom, pad=12)
        bar.pack(fill="x")
        line1 = tk.Frame(bar.inner, bg=C["card"])
        line1.pack(fill="x")
        tk.Label(line1, text="输出到", bg=C["card"], fg=C["muted"], font=(F, 9)).pack(side="left")
        ttk.Entry(line1, textvariable=self.v["out_dir"], width=46).pack(side="left", padx=8, ipady=3)
        RButton(line1, "选择", self.pick_out, kind="ghost", w=62, h=28, bg=C["card"]).pack(side="left")
        tk.Label(line1, text="留空则与源文件同目录", bg=C["card"], fg=C["faint"], font=(F, 8)).pack(side="left", padx=(8, 0))
        tk.Label(line1, text="后缀", bg=C["card"], fg=C["muted"], font=(F, 9)).pack(side="left", padx=(18, 6))
        ttk.Entry(line1, textvariable=self.v["suffix"], width=10).pack(side="left", ipady=3)
        tk.Label(line1, text="重名", bg=C["card"], fg=C["muted"], font=(F, 9)).pack(side="left", padx=(18, 6))
        ttk.Combobox(line1, textvariable=self.v["policy"], values=["自动改名", "直接覆盖", "跳过"],
                     state="readonly", width=10).pack(side="left")

        line2 = tk.Frame(bar.inner, bg=C["card"])
        line2.pack(fill="x", pady=(12, 0))
        self.btn_start = RButton(line2, "开始处理", self.on_start, w=126, h=40, bg=C["card"], fs=11)
        self.btn_start.pack(side="left")
        self.btn_cancel = RButton(line2, "取消", self.on_cancel, kind="danger", w=82, h=40, bg=C["card"])
        self.btn_cancel.pack(side="left", padx=8)
        self.btn_cancel.set_enabled(False)
        RButton(line2, "打开输出目录", self.open_out, kind="ghost", w=112, h=40, bg=C["card"]).pack(side="left")
        RButton(line2, "复制命令", self.copy_cmd, kind="ghost", w=88, h=40, bg=C["card"]).pack(side="left", padx=8)

        info = tk.Frame(line2, bg=C["card"])
        info.pack(side="left", fill="x", expand=True, padx=14)
        self.pbar = ttk.Progressbar(info, style="Accent.Horizontal.TProgressbar", maximum=100)
        self.pbar.pack(fill="x", pady=(6, 4))
        row = tk.Frame(info, bg=C["card"])
        row.pack(fill="x")
        tk.Label(row, textvariable=self.v["prog"], bg=C["card"], fg=C["muted"], font=(F, 9)).pack(side="left")
        tk.Label(row, textvariable=self.v["status"], bg=C["card"], fg=C["muted"], font=(F, 9)).pack(side="left", padx=(10, 0))

        # 命令预览
        self.preview_on = tk.BooleanVar(value=self.winfo_screenheight() >= 1000)
        pv = Card(bottom, pad=10)
        pv.pack(fill="x", pady=(10, 0))
        ph = tk.Frame(pv.inner, bg=C["card"])
        ph.pack(fill="x")
        tk.Label(ph, text="命令预览", bg=C["card"], fg=C["muted"], font=(F, 9, "bold")).pack(side="left")
        tk.Checkbutton(ph, text="显示", variable=self.preview_on, bg=C["card"], font=(F, 9),
                       activebackground=C["card"], selectcolor="#FFFFFF", bd=0,
                       highlightthickness=0, padx=2,
                       command=self._toggle_preview).pack(side="right", padx=(0, 2), pady=2)
        self.txt_cmd = tk.Text(pv.inner, height=2, wrap="word", bd=0, relief="flat",
                               bg=C["dark"], fg="#D6DCE8", insertbackground="#D6DCE8",
                               font=("Consolas", 9), padx=10, pady=8)
        self.txt_cmd.pack(fill="x", pady=(6, 0))
        self.txt_cmd.configure(state="disabled")
        self._toggle_preview()

    def _wheel(self, e):
        # 只在自己身上处理滚轮，比 winfo_containing 全窗查找快得多
        try:
            w = str(e.widget)
            if not (w == str(self.pcanvas) or w.startswith(str(self.pform))):
                return
            self.pcanvas.yview_scroll(int(-1 * (e.delta / 120)), "units")
        except Exception:
            pass

    def _toggle_preview(self):
        if self.preview_on.get():
            self.txt_cmd.pack(fill="x", pady=(6, 0))
        else:
            self.txt_cmd.pack_forget()

    def _hover(self, row, key, on):
        if key == self.cur_task:
            return
        row.configure(bg=C["hover"] if on else C["sidebar"])
        for w in row.winfo_children():
            if isinstance(w, tk.Label):
                w.configure(bg=C["hover"] if on else C["sidebar"])

    # ---------------- 任务切换
    def select_task(self, key):
        if self.running or key == self.cur_task and self.pblocks.get(key) is not None:
            return
        old = self.cur_task
        self.cur_task = key
        for k in {old, key}:                       # 只改变色的两项
            if k not in self.sidebar_rows:
                continue
            row, bar, lbl = self.sidebar_rows[k]
            active = (k == key)
            row.configure(bg=C["accent_soft"] if active else C["sidebar"])
            lbl.configure(bg=C["accent_soft"] if active else C["sidebar"],
                          fg=C["accent"] if active else C["text"],
                          font=(F, 10, "bold") if active else (F, 10))
            bar.configure(bg=C["accent"] if active else C["sidebar"])
        t = TASK_MAP[key]
        self.lbl_title.configure(text=t["name"])
        self.lbl_desc.configure(text=t["desc"])
        self.render_params()
        self._refresh_preview(immediate=True)

    def _combo(self, var, values, width=17):
        return ttk.Combobox(self._pc, textvariable=var, values=values, state="readonly", width=width)

    def _entry(self, var, width=17):
        return ttk.Entry(self._pc, textvariable=var, width=width)

    def _clip_box(self):
        """片段列表：多行文本框（tk.Text 不支持 textvariable，取值时单独读）"""
        wrap = tk.Frame(self._pc, bg=C["card"])
        txt = tk.Text(wrap, height=3, bd=0, relief="flat", bg="#F7F9FC", fg=C["text"],
                      insertbackground=C["text"], font=("Consolas", 9), padx=8, pady=6,
                      highlightthickness=1, highlightbackground=C["border"],
                      highlightcolor=C["accent"], wrap="none")
        txt.pack(fill="both", expand=True)
        txt.insert("1.0", self.v["clips"].get())
        txt.bind("<KeyRelease>", lambda e: self.v["clips"].set(txt.get("1.0", "end-1c")))
        self._clip_boxes[self.cur_task] = txt
        return wrap

    def _render_presets(self):
        """把当前任务的预设画成一行小胶囊按钮（放在「参数」标题右边）。缓存起来复用。"""
        task = self.cur_task
        row = self.prows.get(task)
        if row is None:
            row = tk.Frame(self.prow, bg=C["card"])
            self.prows[task] = row
            items = TASK_PRESETS.get(task) or []
            if items:
                tk.Label(row, text="预设", bg=C["card"], fg=C["faint"],
                         font=(F, 9)).pack(side="left", padx=(0, 8))
            for name, vals, tip in items:
                w = sum(15 if ord(ch) > 127 else 8 for ch in name) + 26
                RButton(row, name, lambda n=name, v=vals, t=tip: self.apply_preset(n, v, t),
                        kind="ghost", w=w, h=26, bg=C["card"]).pack(side="left", padx=(0, 6))
        for k, r in self.prows.items():      # 别的任务的行一律收起来（pack_forget 可重复调用）
            if k != task:
                r.pack_forget()
        if not row.winfo_manager():
            row.pack(side="left")

    def apply_preset(self, name, vals, tip=""):
        """套用预设：只改参数，不覆盖已经选好的文件。"""
        if self.running:
            return
        for k, v in vals.items():
            if k in self.v:
                self.v[k].set(v)
        txt = self._clip_boxes.get(self.cur_task)
        if "clips" in vals and txt is not None:
            try:
                txt.delete("1.0", "end")
                txt.insert("1.0", vals["clips"])
            except tk.TclError:
                pass
        self.v["status"].set("已套用预设：%s —— %s" % (name, tip) if tip else "已套用预设：%s" % name)
        self._refresh_preview()

    def render_params(self):
        """每个任务的参数块只建一次，之后切换只做 pack / pack_forget。"""
        task = self.cur_task
        self._render_presets()
        for k, fr in self.pblocks.items():
            if k != task:
                fr.pack_forget()
        blk = self.pblocks.get(task)
        if blk is None:
            blk = tk.Frame(self.pform, bg=C["card"])
            self.pblocks[task] = blk
            self._clip_boxes.pop(task, None)
            self._pc = blk
            blk.pack(fill="x")
            self._fields_params(task)
            self._pc = self.pform
        elif not blk.winfo_ismapped():
            blk.pack(fill="x")
        h = self.pheight.get(task)
        if h is None:                      # 只是首次进来量一次高度
            self.pform.update_idletasks()
            h = blk.winfo_reqheight() + 8
            self.pheight[task] = h
        self._fit_param_area(h)
        self.pcanvas.yview_moveto(0)

    def _plimit(self):
        return max(300, min(440, self.winfo_screenheight() - 480))

    def _fit_param_area(self, need):
        """按内容真实高度调画布高：超高才出滚动条，别让内容被切掉。"""
        if self._pc_busy:
            return
        self._pc_busy = True
        try:
            limit = self._plimit()
            cur = int(self.pcanvas.cget("height"))
            goal = min(max(need, 120), limit) if need > limit else max(need, 120)
            if need > limit:
                if not self.pvs.winfo_ismapped():
                    self.pvs.pack(side="right", fill="y")
            elif self.pvs.winfo_ismapped():
                self.pvs.pack_forget()
            if cur != goal:
                self.pcanvas.configure(height=goal)
            if self.cur_task:
                self.pheight[self.cur_task] = max(self.pheight.get(self.cur_task) or 0, need)
        finally:
            self._pc_busy = False

    def _fields_params(self, task):
        v = self.v
        fields = []          # (label, widget, span)

        def f(label, widget, span=1):
            fields.append((label, widget, span))

        if task == "clips":
            f("处理方式", self._combo(v["clip_mode"], ["保留片段", "挖掉片段"], 14))
            f("片段列表（一行一段，00:05-00:15）", self._clip_box(), 2)
            f("视频编码", self._combo(v["venc"], [k for k in VENC_LABEL if "复制" not in k], 22))
            f("画质 CRF", self._entry(v["crf"], 10))
            f("编码速度", self._combo(v["preset"], PRESETS, 12))
            f("音频码率", self._combo(v["abr"], ["96k", "128k", "192k", "256k", "320k"], 12))

        elif task == "speed":
            f("速度", self._combo(v["speed_rate"], ["0.5x", "0.75x", "1.25x", "1.5x", "2x", "2.5x", "3x", "4x"], 12))
            f("音调", self._combo(v["pitch_keep"], ["保持原音调（推荐）", "音调跟着变（花栗鼠 / 低沉）"], 24), 2)
            f("视频编码", self._combo(v["venc"], [k for k in VENC_LABEL if "复制" not in k], 22))
            f("画质 CRF", self._entry(v["crf"], 10))
            f("编码速度", self._combo(v["preset"], PRESETS, 12))
            f("音频码率", self._combo(v["abr"], ["96k", "128k", "192k"], 12))
            f("", ttk.Checkbutton(self._pc, text="去掉音频", variable=v["mute"]), 2)

        elif task == "mixbgm":
            f("背景音乐文件", self._row_pick(v["bgm"], self.pick_bgm, 24), 2)
            f("音乐音量 %", self._entry(v["bgm_vol"], 10))
            f("原声音量 %", self._entry(v["orig_vol"], 10))
            f("结尾淡出（秒）", self._entry(v["fade_out"], 10))
            f("视频编码", self._combo(v["venc"], [k for k in VENC_LABEL if "复制" not in k], 22))
            f("画质 CRF", self._entry(v["crf"], 10))
            f("音频码率", self._combo(v["abr"], ["128k", "192k", "256k"], 12))
            f("", ttk.Checkbutton(self._pc, text="音乐循环铺满整个视频", variable=v["bgm_loop"]), 2)
            f("", ttk.Checkbutton(self._pc, text="画面直接复制（不重编码，很快）", variable=v["vcopy"]), 2)

        elif task == "convert":
            f("目标格式", self._combo(v["ext"], ["mp4", "mkv", "mov", "webm", "avi", "ts"], 12))
            f("视频编码", self._combo(v["venc"], list(VENC_LABEL.keys()), 22))
            f("画质 CRF", self._entry(v["crf"], 10))
            f("编码速度", self._combo(v["preset"], PRESETS, 12))
            f("分辨率", self._combo(v["res"], RES_OPTS, 14))
            f("帧率", self._combo(v["fps"], FPS_OPTS, 12))
            f("音频处理", self._combo(v["aenc"], AENC_OPTS, 20))
            f("音频码率", self._combo(v["abr"], ["96k", "128k", "160k", "192k", "256k", "320k"], 12))

        elif task == "compress":
            f("压缩方式", self._combo(v["cmode"], ["按画质", "按目标体积"], 14))
            f("画质 CRF", self._entry(v["crf"], 10))
            f("目标体积 MB", self._entry(v["target_mb"], 10))
            f("编码速度", self._combo(v["preset"], PRESETS, 12))
            f("分辨率上限", self._combo(v["res"], RES_OPTS, 14))
            f("音频码率", self._combo(v["abr"], ["64k", "96k", "128k", "160k", "192k"], 12))

        elif task == "trim":
            f("起点", self._entry(v["start"], 12))
            f("终点", self._entry(v["end"], 12))
            f("视频编码", self._combo(v["venc"], [k for k in VENC_LABEL if "复制" not in k], 22))
            f("画质 CRF", self._entry(v["crf"], 10))
            f("音频码率", self._combo(v["abr"], ["96k", "128k", "192k", "256k", "320k"], 12))
            f("", ttk.Checkbutton(self._pc, text="无损复制流（快，切点落在关键帧）",
                                  variable=v["copy_mode"]))

        elif task == "split":
            f("分割方式", self._combo(v["smode"], ["每段时长", "平均段数"], 14))
            f("每段时长（秒）", self._entry(v["seg_len"], 10))
            f("平均分几段", self._entry(v["seg_num"], 10))
            f("", ttk.Checkbutton(self._pc, text="无损复制流（不重编码，快）", variable=v["copy_mode"]))

        elif task == "merge":
            f("合并方式", self._combo(v["mmode"], ["快速合并（同编码，不重编码）", "兼容合并（重新编码）"], 26, ), 2)
            f("视频编码", self._combo(v["venc"], [k for k in VENC_LABEL if "复制" not in k], 22))
            f("画质 CRF", self._entry(v["crf"], 10))
            tk.Label(self._pc, text="列表里的顺序就是拼接顺序，用右上角 ↑ ↓ 调整；"
                                      "快速合并要求各文件编码参数一致，不一致就用兼容合并。",
                     bg=C["card"], fg=C["faint"], font=(F, 8), wraplength=640,
                     justify="left").grid(row=90, column=0, columnspan=4, sticky="w", pady=(8, 0))

        elif task == "stack":
            f("排列方式", self._combo(v["stack_dir"], ["左右并排", "上下叠放"], 14))
            f("统一尺寸", self._combo(v["stack_size"],
                                    ["自动（取两者较小）", "720", "1080", "1440", "2160"], 20))
            f("声音", self._combo(v["stack_audio"],
                                   ["两路混音", "只用第一个的声音", "不要声音"], 18))
            f("视频编码", self._combo(v["venc"], [k for k in VENC_LABEL if "复制" not in k], 22))
            f("画质 CRF", self._entry(v["crf"], 10))
            f("编码速度", self._combo(v["preset"], PRESETS, 12))
            tk.Label(self._pc, text="需要正好两个视频：列表里的第 1、2 个就是左边/上边那个。"
                                      "时长以较短的一条为准。",
                     bg=C["card"], fg=C["faint"], font=(F, 8), wraplength=640,
                     justify="left").grid(row=90, column=0, columnspan=4, sticky="w", pady=(8, 0))

        elif task == "adjust":
            f("宽度", self._entry(v["scale_w"], 10))
            f("高度", self._entry(v["scale_h"], 10))
            f("裁剪 宽x高", self._entry(v["crop"], 10))
            f("旋转 / 翻转", self._combo(v["rotate"], ["不旋转", "顺时针 90°", "逆时针 90°",
                                                   "旋转 180°", "水平翻转", "垂直翻转"], 14))
            f("帧率", self._combo(v["fps"], FPS_OPTS, 12))
            f("音量倍数", self._entry(v["volume"], 10))
            f("视频编码", self._combo(v["venc"], [k for k in VENC_LABEL if "复制" not in k], 22))
            f("画质 CRF", self._entry(v["crf"], 10))
            f("", ttk.Checkbutton(self._pc, text="去掉音频", variable=v["mute"]), 2)

        elif task == "watermark":
            f("水印类型", self._combo(v["wm_type"], ["文字", "图片"], 12))
            f("位置", self._combo(v["pos"], POSITIONS, 12))
            f("文字内容", self._entry(v["wm_text"], 20))
            f("字号", self._entry(v["wm_size"], 10))
            f("颜色", self._combo(v["wm_color"], ["白色", "黑色", "黄色", "红色", "灰色"], 12))
            f("透明度 0.1–1", self._entry(v["wm_alpha"], 10))
            f("图片文件", self._row_pick(v["wm_image"], self.pick_wm_image, 20), 2)
            f("图片宽度占比 %", self._entry(v["wm_scale"], 10))
            f("视频编码", self._combo(v["venc"], [k for k in VENC_LABEL if "复制" not in k], 22))
            f("画质 CRF", self._entry(v["crf"], 10))

        elif task == "subtitle":
            f("字幕文件", self._row_pick(v["sub_path"], self.pick_sub, 22), 2)
            f("字号", self._entry(v["sub_size"], 10))
            f("描边粗细", self._entry(v["sub_outline"], 10))
            f("位置", self._combo(v["sub_pos"], ["底部", "居中", "顶部"], 12))
            f("视频编码", self._combo(v["venc"], [k for k in VENC_LABEL if "复制" not in k], 22))
            f("画质 CRF", self._entry(v["crf"], 10))

        elif task == "gif":
            f("帧率", self._combo(v["gif_fps"], ["8", "10", "12", "15", "20", "25"], 12))
            f("宽度", self._combo(v["gif_w"], ["320", "480", "640", "800"], 12))
            f("起点", self._entry(v["start"], 12))
            f("终点", self._entry(v["end"], 12))

        elif task == "audio":
            f("输出格式", self._combo(v["afmt"], AUDIO_FMT + ["copy"], 12))
            f("码率", self._combo(v["abr"], ["96k", "128k", "160k", "192k", "256k", "320k"], 12))
            f("采样率", self._combo(v["ar"], ["自动", "44100", "48000", "22050"], 12))
            f("声道", self._combo(v["ch"], ["自动", "单声道", "双声道"], 12))
            f("起点", self._entry(v["start"], 12))
            f("终点", self._entry(v["end"], 12))

        elif task == "amerge":
            f("输出格式", self._combo(v["afmt"], AUDIO_FMT, 12))
            f("码率", self._combo(v["abr"], ["96k", "128k", "192k", "256k", "320k"], 12))
            f("采样率", self._combo(v["ar"], ["自动", "44100", "48000"], 12))
            f("声道", self._combo(v["ch"], ["自动", "单声道", "双声道"], 12))

        elif task == "image":
            f("输出格式", self._combo(v["ifmt"], ["jpg", "png", "webp", "bmp"], 12))
            f("宽度（px）", self._entry(v["img_w"], 10))
            f("JPEG 质量 2–31", self._entry(v["img_q"], 10))

        f("额外参数", self._entry(v["extra"], 22))

        # 三列排布
        COLS = 3
        col = 0
        row = 0
        for label, widget, span in fields:
            if span >= 2:
                if col != 0:
                    row += 1
                    col = 0
                if label:
                    tk.Label(self._pc, text=label, bg=C["card"], fg=C["muted"],
                             font=(F, 9)).grid(row=row * 2, column=0, sticky="w", pady=(0, 2))
                    widget.grid(row=row * 2 + 1, column=0, columnspan=COLS * 2 - 1, sticky="we", pady=(0, 8))
                else:
                    widget.grid(row=row * 2 + 1, column=0, columnspan=COLS * 2 - 1, sticky="w", pady=(0, 8))
                row += 1
                continue
            if label:
                tk.Label(self._pc, text=label, bg=C["card"], fg=C["muted"],
                         font=(F, 9)).grid(row=row * 2, column=col * 2, sticky="w", pady=(0, 2))
                widget.grid(row=row * 2 + 1, column=col * 2, sticky="we", padx=(0, 18), pady=(0, 8))
            else:
                widget.grid(row=row * 2 + 1, column=col * 2, sticky="w", padx=(0, 18), pady=(0, 8))
            col += 1
            if col >= COLS:
                col = 0
                row += 1
        for i in range(COLS):
            self._pc.columnconfigure(i * 2, weight=1)

    def _row_pick(self, var, cmd, width=20):
        wrap = tk.Frame(self._pc, bg=C["card"])
        ttk.Entry(wrap, textvariable=var, width=width).pack(side="left", fill="x", expand=True)
        RButton(wrap, "浏览", cmd, kind="ghost", w=58, h=28, bg=C["card"]).pack(side="left", padx=(6, 0))
        return wrap

    # ---------------- ffmpeg
    def _detect(self, silent=True):
        ff, fp = find_tools(self.v["ffdir"].get().strip() or None)
        ver = tool_ok(ff)
        if ver:
            self.ffmpeg, self.ffprobe = ff, fp
            self.v["ffdir"].set(ff)
            short = re.sub(r"^ffmpeg version\s*", "", ver).split(" Copyright")[0]
            self.v["ffchip"].set("ffmpeg 已就绪\n" + short[:34])
            self.chip.configure(fg=C["ok"], bg="#EAF7EF")
        else:
            self.ffmpeg = self.ffprobe = None
            self.v["ffchip"].set("未找到 ffmpeg，点下面手动指定")
            self.chip.configure(fg=C["danger"], bg="#FBEAEA")
            if not silent:
                messagebox.showwarning("没找到 ffmpeg", "常见位置都没找到 ffmpeg.exe，请手动选一次。")

    def pick_ffmpeg(self):
        p = filedialog.askopenfilename(title="选择 ffmpeg.exe",
                                       filetypes=[("ffmpeg", "ffmpeg.exe"), ("可执行文件", "*.exe")])
        if not p:
            return
        if not tool_ok(p):
            messagebox.showerror("不可用", "这个文件跑不起来，请确认选的是 ffmpeg.exe")
            return
        self.ffmpeg = p
        cand = os.path.join(os.path.dirname(p), "ffprobe.exe")
        self.ffprobe = cand if os.path.isfile(cand) else shutil.which("ffprobe")
        self.v["ffdir"].set(p)
        self._detect(True)

    # ---------------- 文件
    def _accept(self, path):
        exts = TASK_MAP[self.cur_task]["exts"]
        if self.cur_task in ("merge", "amerge"):
            exts = VIDEO_EXTS + AUDIO_EXTS
        return os.path.splitext(path)[1].lower() in exts
    def _add(self, paths):
        n = 0
        for p in paths:
            p = os.path.abspath(p)
            if not os.path.isfile(p) or not self._accept(p) or any(f["path"] == p for f in self.files):
                continue
            info = probe(self.ffprobe, p)
            self.files.append({"path": p, "info": info, "status": "待处理"})
            n += 1
        self._redraw_tree()
        if n:
            self.v["status"].set("已加入 %d 个文件" % n)
        self._refresh_preview()

    def _redraw_tree(self):
        self.tree.delete(*self.tree.get_children())
        if getattr(self, "hint", None):
            if self.files:
                self.hint.place_forget()
            else:
                self.hint.place(relx=0.5, rely=0.5, anchor="center")
                self.hint.lift()
        for i, f in enumerate(self.files):
            info = f["info"]
            bits = []
            if info.get("dur"):
                bits.append(hms(info["dur"]))
            if info.get("w"):
                bits.append("%dx%d" % (info["w"], info["h"]))
            if info.get("size"):
                bits.append(pretty_size(info["size"]))
            if not bits:
                bits.append(pretty_size(os.path.getsize(f["path"])))
            self.tree.insert("", "end", iid=str(i), text=os.path.basename(f["path"]),
                             values=(" · ".join(bits), f.get("status", "待处理")))

    def add_files(self):
        exts = TASK_MAP[self.cur_task]["exts"] if self.cur_task not in ("merge", "amerge") \
            else VIDEO_EXTS + AUDIO_EXTS
        paths = filedialog.askopenfilenames(
            title="选择文件", filetypes=[("支持的文件", " ".join("*" + e for e in exts)), ("所有文件", "*.*")])
        if paths:
            self._add(list(paths))

    def add_folder(self):
        d = filedialog.askdirectory(title="选择文件夹")
        if not d:
            return
        found = []
        for root, _dirs, names in os.walk(d):
            for n in names:
                p = os.path.join(root, n)
                if self._accept(p):
                    found.append(p)
        if not found:
            messagebox.showinfo("没有找到", "这个文件夹里没有当前任务支持的文件。")
            return
        self._add(sorted(found))

    def _drain_drops(self):
        """定时从拖放队列取路径（窗口过程不能直接调 Tk）。"""
        if DROP_QUEUE:
            got = list(DROP_QUEUE)
            del DROP_QUEUE[:]
            self._drop_paths(got)
        # 空闲时拉长间隔，减少无意义的主循环唤醒
        self._drain_next = self.after(150 if DROP_QUEUE else 200, self._drain_drops)

    def _drop_paths(self, paths):
        """拖拽进来的路径：文件夹自动展开，按当前任务过滤，再分批读信息。"""
        if self.running:
            self.v["status"].set("正在处理，等这批跑完再拖")
            return
        expanded = []
        for p in paths:
            if os.path.isdir(p):
                for r, _dirs, names in os.walk(p):
                    expanded.extend(os.path.join(r, n) for n in names)
            else:
                expanded.append(p)
        seen = set(f["path"] for f in self.files)
        accept, skip, dup = [], 0, 0
        for p in expanded:
            p = os.path.abspath(p)
            if p in seen:
                dup += 1
                continue
            if not os.path.isfile(p) or not self._accept(p):
                skip += 1
                continue
            seen.add(p)
            accept.append(p)
        if not accept:
            if dup and not skip:
                self.v["status"].set("这些文件已经在列表里了")
            elif skip:
                self.v["status"].set("拖进来的 %d 个文件当前任务用不了" % skip)
            else:
                self.v["status"].set("没有可添加的文件")
            return
        for p in accept:
            self.files.append({"path": p, "info": {}, "status": "读取信息…"})
        self._redraw_tree()
        self._probe_q = list(accept)
        self._probe_skip = skip
        self._probe_dup = dup
        self._probe_added = 0
        self.after(5, self._probe_chunk)

    def _probe_chunk(self):
        """分批读元信息，避免一次拖几十个文件时界面卡住。"""
        q = getattr(self, "_probe_q", [])
        t0 = time.time()
        while q and time.time() - t0 < 0.2:
            p = q.pop(0)
            for f in self.files:
                if f["path"] == p:
                    f["info"] = probe(self.ffprobe, p)
                    f["status"] = "待处理"
                    self._probe_added = getattr(self, "_probe_added", 0) + 1
                    break
        self._probe_q = q
        self._redraw_tree()
        if q:
            self.after(10, self._probe_chunk)
            return
        self._refresh_preview()
        added = getattr(self, "_probe_added", 0)
        skip = getattr(self, "_probe_skip", 0)
        dup = getattr(self, "_probe_dup", 0)
        msg = "已加入 %d 个文件" % added if added else "文件已加入"
        tails = []
        if skip:
            tails.append("%d 个格式不适用已跳过" % skip)
        if dup:
            tails.append("%d 个重复已忽略" % dup)
        if tails:
            msg += "（" + "，".join(tails) + "）"
        self.v["status"].set(msg)

    def remove_sel(self):
        idxs = sorted((int(i) for i in self.tree.selection()), reverse=True)
        for i in idxs:
            if 0 <= i < len(self.files):
                del self.files[i]
        self._redraw_tree()
        self._refresh_preview()

    def clear(self):
        self.files.clear()
        self._redraw_tree()
        self._refresh_preview()

    def _move(self, delta):
        sel = self.tree.selection()
        if not sel:
            return
        i = int(sel[0])
        j = i + delta
        if 0 <= i < len(self.files) and 0 <= j < len(self.files):
            self.files[i], self.files[j] = self.files[j], self.files[i]
            self._redraw_tree()
            self.tree.selection_set(str(j))

    def move_up(self):
        self._move(-1)

    def move_down(self):
        self._move(1)

    def pick_out(self):
        d = filedialog.askdirectory(title="选择输出目录")
        if d:
            self.v["out_dir"].set(d)

    def pick_sub(self):
        p = filedialog.askopenfilename(title="选择字幕", filetypes=[("字幕", "*.srt *.ass")])
        if p:
            self.v["sub_path"].set(p)

    def pick_bgm(self):
        p = filedialog.askopenfilename(title="选择背景音乐",
                                       filetypes=[("音频", "*.mp3 *.m4a *.aac *.wav *.flac *.ogg *.opus"),
                                                  ("所有文件", "*.*")])
        if p:
            self.v["bgm"].set(p)
            self.v["status"].set("背景音乐：%s" % os.path.basename(p))

    def pick_wm_image(self):
        p = filedialog.askopenfilename(title="选择水印图片",
                                       filetypes=[("图片", "*.png *.jpg *.jpeg *.bmp *.webp")])
        if p:
            self.v["wm_image"].set(p)

    # ---------------- 预览
    def _opts(self):
        o = {}
        bools = getattr(self, "bools", ())
        for k, var in self.v.items():
            if k in bools:
                try:
                    val = var.get()
                except tk.TclError:
                    o[k] = False
                    continue
                if isinstance(val, str):
                    val = val.strip().lower() not in ("", "0", "false", "no", "off", "none")
                o[k] = bool(val)
                continue
            try:
                o[k] = var.get()
            except tk.TclError:
                o[k] = ""
        if self.cur_task == "clips":
            box = self._clip_boxes.get("clips")
            if box is not None:
                try:
                    o["clips"] = box.get("1.0", "end-1c")
                except tk.TclError:
                    pass
        return o

    def _ext_for(self):
        t = self.cur_task
        if t == "gif":
            return "gif"
        if t in ("audio", "amerge"):
            f = self.v["afmt"].get()
            if f == "copy":
                return os.path.splitext(self.files[0]["path"])[1].lstrip(".") if self.files else "m4a"
            return f
        if t == "image":
            return self.v["ifmt"].get()
        if t == "stack":
            return "mp4"
        if t == "convert":
            return self.v["ext"].get()
        if self.files:
            return os.path.splitext(self.files[0]["path"])[1].lstrip(".") or "mp4"
        return "mp4"

    def _preview_path(self):
        src = self.files[0]["path"] if self.files else r"D:\video\示例.mp4"
        base = os.path.splitext(os.path.basename(src))[0]
        d = self.v["out_dir"].get().strip() or os.path.dirname(src)
        ext = self._ext_for()
        if self.cur_task == "merge":
            return os.path.join(d, base + "_合并." + ext)
        if self.cur_task == "stack":
            return os.path.join(d, base + "_拼接." + ext)
        return os.path.join(d, "%s%s.%s" % (base, self.v["suffix"].get().strip(), ext))

    def _refresh_preview(self, immediate=False):
        if not getattr(self, "txt_cmd", None):
            return
        if self._preview_job:
            try:
                self.after_cancel(self._preview_job)
            except Exception:
                pass
            self._preview_job = 0
        if immediate:
            self._do_preview()
        else:
            self._preview_job = self.after(260, self._do_preview)

    def _do_preview(self):
        self._preview_job = 0
        ff = self.ffmpeg or "ffmpeg.exe"
        o = self._opts()
        srcs = [f["path"] for f in self.files] if self.cur_task in ("merge", "amerge", "stack") else \
            ([self.files[0]["path"]] if self.files else [r"D:\video\示例.mp4"])
        if self.cur_task == "merge" and len(srcs) < 2:
            srcs = srcs + [r"D:\video\第二段.mp4"]
        if self.cur_task == "stack" and len(srcs) < 2:
            srcs = srcs + [r"D:\video\第二段.mp4"]
        if self.files:
            o["_dur"] = self.files[0]["info"]["dur"] or 0
            o["_has_audio"] = bool(self.files[0]["info"].get("acodec"))
            o["_info"] = [self.files[i]["info"] for i in range(min(len(self.files), 2))]
        dst = self._preview_path()
        try:
            steps = build_steps(self.cur_task, o, srcs, dst, ff, tmpdir=".")
            text = "\n\n".join(qcmd(s[0]) for s in steps).strip()
        except Exception as exc:
            text = "（参数还不完整：%s）" % exc
        if text == self._last_cmd:      # 命令没变就别重排了
            return
        self._last_cmd = text
        self.txt_cmd.configure(state="normal")
        self.txt_cmd.delete("1.0", "end")
        self.txt_cmd.insert("1.0", text)
        self.txt_cmd.configure(state="disabled")
        # 按折行后的行数自适应高度（2~3 行）。这里用字宽估算，
        # 千万别用 Text.count(...,"displaylines")——那条命令会把整段长命令逐字排版，
        # 一条命令要花几秒钟，正是界面卡顿的元凶。
        h = max(2, min(self._wrap_lines(text), 3))
        if h != int(self.txt_cmd.cget("height")):
            self.txt_cmd.configure(height=h)
        self._fit_window()

    def _wrap_lines(self, text):
        try:
            w = max(240, self.txt_cmd.winfo_width() - 22)
            f = tkfont.Font(font=self.txt_cmd.cget("font"))
            n = 0
            for ln in text.split("\n"):
                n += max(1, -(-f.measure(ln) // w)) if ln else 1
            return n
        except Exception:
            return 2

    def _fit_window(self):
        """内容变高时只把窗口向下长一点（不超过屏幕可用高度），不压缩文件列表。
        用 after_idle 合并连续请求，避免一次操作里反复算布局。"""
        if self._fit_job:
            return
        self._fit_job = self.after_idle(self._do_fit)

    def _do_fit(self):
        self._fit_job = 0
        try:
            sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
            need_w = max(1220, self.winfo_reqwidth())
            need_h = max(700, self.winfo_reqheight())
            w = min(need_w, sw - 40)
            h = min(need_h, sh - 50)
            cur_w, cur_h = self.winfo_width(), self.winfo_height()
            if w > cur_w or h > cur_h:
                self.geometry("%dx%d" % (max(w, cur_w), max(h, cur_h)))
        except Exception:
            pass

    def copy_cmd(self):
        self.clipboard_clear()
        self.clipboard_append(self.txt_cmd.get("1.0", "end").strip())
        self.v["status"].set("命令已复制")

    # ---------------- 任务构建
    def _build_jobs(self):
        o = self._opts()
        task = self.cur_task
        outdir = o["out_dir"].strip()
        suffix = o["suffix"].strip()
        ext = self._ext_for()
        jobs = []

        def outpath(src, name=None):
            d = outdir or os.path.dirname(src)
            os.makedirs(d, exist_ok=True)
            base = name or os.path.splitext(os.path.basename(src))[0]
            return os.path.join(d, "%s%s.%s" % (base, suffix, ext))

        if task == "stack":
            if len(self.files) < 2:
                messagebox.showinfo("需要两个视频", "双画面拼接要刚好两个视频：列表里的第 1、2 个就是左边/上边那个。")
                return []
            srcs = [self.files[0]["path"], self.files[1]["path"]]
            base = os.path.splitext(os.path.basename(srcs[0]))[0]
            dst = outpath(srcs[0], base + "_拼接")
            if os.path.abspath(dst) in [os.path.abspath(p) for p in srcs]:
                messagebox.showerror("会覆盖原文件", "输出和源文件同名，改个后缀或换个输出目录。")
                return []
            o2 = dict(o)
            o2["_info"] = [self.files[0]["info"], self.files[1]["info"]]
            o2["_dur"] = min(self.files[0]["info"]["dur"] or 0, self.files[1]["info"]["dur"] or 0)
            steps = build_steps(task, o2, srcs, dst, self.ffmpeg, None)
            jobs.append({"idx": 0, "srcs": srcs, "dst": dst, "steps": steps,
                         "dur": o2["_dur"], "tmp": None})
            return jobs

        if task in ("merge", "amerge"):
            if len(self.files) < 2:
                messagebox.showinfo("至少要两个文件", "合并需要至少两个文件，列表顺序就是拼接顺序。")
                return []
            srcs = [f["path"] for f in self.files]
            tmp = tempfile.mkdtemp(prefix="fftb_")
            base = os.path.splitext(os.path.basename(srcs[0]))[0]
            dst = outpath(srcs[0], base + "_合并")
            o2 = dict(o)
            o2["_durs"] = [f["info"]["dur"] or 0 for f in self.files]
            steps = build_steps(task, o2, srcs, dst, self.ffmpeg, tmp)
            jobs.append({"idx": 0, "srcs": srcs, "dst": dst, "steps": steps,
                         "dur": sum(f["info"]["dur"] or 0 for f in self.files), "tmp": tmp})
            return jobs

        for i, f in enumerate(self.files):
            src = f["path"]
            dst = outpath(src)
            if os.path.exists(dst) and os.path.abspath(dst) != os.path.abspath(src):
                if o["policy"] == "跳过":
                    f["status"] = "已存在，跳过"
                    continue
                if o["policy"] == "自动改名":
                    k = 1
                    cand = dst
                    while os.path.exists(cand):
                        cand = os.path.join(os.path.dirname(dst), "%s%s(%d).%s" % (
                            os.path.splitext(os.path.basename(dst))[0], "", k, ext))
                        k += 1
                    dst = cand
            if os.path.abspath(dst) == os.path.abspath(src):
                messagebox.showerror("会覆盖原文件", "输出和源文件同名：\n%s\n\n改个后缀或换个输出目录。" % src)
                return []
            o2 = dict(o)
            o2["_dur"] = f["info"]["dur"] or 0
            o2["_durs"] = [f["info"]["dur"] or 0]
            o2["_has_audio"] = bool(f["info"].get("acodec"))
            if task == "watermark" and o.get("wm_type") == "图片":
                if not o.get("wm_image") or not os.path.isfile(o["wm_image"]):
                    messagebox.showerror("缺水印图片", "选了图片水印但没挑图片。")
                    return []
            tmp = tempfile.mkdtemp(prefix="fftb_") if task in ("subtitle", "watermark", "compress", "merge") else None
            if task == "subtitle":
                sub = o.get("sub_path", "")
                if not sub or not os.path.isfile(sub):
                    messagebox.showerror("缺字幕文件", "请先选 .srt / .ass 字幕。")
                    return []
                se = os.path.splitext(sub)[1].lstrip(".").lower()
                o2["sub_ext"] = se
                shutil.copyfile(sub, os.path.join(tmp, "sub." + se))
            if task == "watermark":
                font = r"C:\Windows\Fonts\msyh.ttc"
                if o.get("wm_type") == "文字":
                    if not os.path.isfile(font):
                        font = r"C:\Windows\Fonts\simhei.ttf"
                    shutil.copyfile(font, os.path.join(tmp, "font.ttf"))
                    with open(os.path.join(tmp, "wm.txt"), "w", encoding="utf-8") as fh:
                        fh.write(o.get("wm_text", "") or "水印")
            if task == "mixbgm":
                bg = (o.get("bgm") or "").strip()
                if not bg or not os.path.isfile(bg):
                    messagebox.showerror("缺背景音乐", "选了配乐混音，但还没挑背景音乐文件。")
                    return []
                if os.path.abspath(bg) == os.path.abspath(src):
                    messagebox.showerror("选错了", "背景音乐不能和源文件是同一个。")
                    return []
            if task == "clips" and not parse_clips(o.get("clips", ""), o2["_dur"] or None):
                messagebox.showerror("片段是空的", "请在片段列表里至少写一段，例如 00:05-00:15。")
                return []
            try:
                steps = build_steps(task, o2, [src], dst, self.ffmpeg, tmp)
            except ValueError as exc:
                messagebox.showerror("参数需要调整", str(exc))
                return []
            job_dur = f["info"]["dur"] or 0
            if task == "clips":
                segs = parse_clips(o.get("clips", ""), o2["_dur"] or None)
                if o.get("clip_mode") == "挖掉片段" and o2["_dur"]:
                    segs = complement(segs, o2["_dur"])
                if segs:
                    job_dur = min(job_dur or 1e9, sum(max(0.0, e - s) for s, e in segs))
            elif task == "speed":
                job_dur = (job_dur or 0) / speed_rate(o)
            jobs.append({"idx": i, "srcs": [src], "dst": dst, "steps": steps,
                         "dur": job_dur, "tmp": tmp})
        return jobs

    # ---------------- 执行
    def on_start(self):
        if self.running:
            return
        if not self.files:
            messagebox.showinfo("先加文件", "请先添加要处理的文件。")
            return
        if not self.ffmpeg and not self._detect(False):
            return
        for key in ("start", "end"):
            if self.v[key].get().strip() and parse_time(self.v[key].get()) is None:
                messagebox.showerror("时间格式不对", "时间写 90 / 1:30 / 00:01:30.5 都可以。")
                return
        if self.v["wm_type"].get() == "文字" and self.cur_task == "watermark" and not self.v["wm_text"].get().strip():
            messagebox.showerror("水印是空的", "文字水印内容不能为空。")
            return

        self.jobs = self._build_jobs()
        if not self.jobs:
            return
        for j in self.jobs:
            if "idx" in j and str(j["idx"]) < str(len(self.files)):
                self.files[j["idx"]]["status"] = "排队中"
        self._redraw_tree()

        self.total_w = sum(max(j["dur"], 1.0) * sum(s[1] for s in j["steps"] if s[1] > 0) for j in self.jobs) or 1.0
        self.done_w = 0.0
        self.cancel_flag.clear()
        self.running = True
        self.btn_start.set_enabled(False)
        self.btn_cancel.set_enabled(True)
        self.pbar.configure(value=0)
        self.v["prog"].set("0%")
        self.v["status"].set("准备中…")
        opts = self._opts()
        threading.Thread(target=self._run, args=(self.jobs, opts), daemon=True).start()

    def _run(self, jobs, opts):
        ok = fail = 0
        self.job_t0 = time.time()
        for job in jobs:
            if self.cancel_flag.is_set():
                break
            if "idx" in job:
                self.q.put(("status", job["idx"], "处理中"))
            self.cur_dur = job["dur"]
            for si, (cmd, weight, cwd) in enumerate(job["steps"]):
                if self.cancel_flag.is_set():
                    break
                self.q.put(("log", "\n>>> %s\n%s\n" % (os.path.basename(job["srcs"][0]), qcmd(cmd))))
                try:
                    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                            text=True, encoding="utf-8", errors="replace",
                                            creationflags=CREATE_NO_WINDOW, cwd=cwd)
                except Exception as exc:
                    self.q.put(("log", "启动失败：%s\n" % exc))
                    fail += 1
                    break
                self.proc = proc
                tail = []
                for line in proc.stdout:
                    line = line.rstrip("\r\n")
                    if not line:
                        continue
                    m = re.match(r"^out_time_us=(\d+)$", line) or re.match(r"^out_time_ms=(\d+)$", line)
                    if m:
                        if weight > 0:
                            self.q.put(("prog", int(m.group(1)) / 1e6, None))
                        continue
                    m = re.match(r"^speed=\s*([\d.]+)x", line)
                    if m:
                        self.q.put(("prog", None, float(m.group(1))))
                        continue
                    if line.startswith(("frame=", "fps=", "bitrate=", "total_size=", "out_time=",
                                        "dup_frames=", "drop_frames=", "progress=", "stream_")):
                        continue
                    tail.append(line)
                    if len(tail) > 40:
                        tail.pop(0)
                    self.q.put(("log", line + "\n"))
                rc = proc.wait()
                self.proc = None
                if self.cancel_flag.is_set():
                    break
                if rc != 0:
                    fail += 1
                    self.q.put(("log", "\n✗ 失败（返回码 %s）\n%s\n" % (rc, "\n".join(tail[-6:]))))
                    if "idx" in job:
                        self.q.put(("status", job["idx"], "失败"))
                    break
                if weight == 0:
                    self.q.put(("log", "（第一遍分析完成，开始正式编码）\n"))
            else:
                if job["steps"]:
                    ok += 1
                    self.done_w += max(job["dur"], 1.0) * sum(s[1] for s in job["steps"] if s[1] > 0)
                if "idx" in job:
                    self.q.put(("status", job["idx"], "完成"))
                continue
            if self.cancel_flag.is_set() and "idx" in job:
                self.q.put(("status", job["idx"], "已取消"))
                try:
                    if os.path.exists(job["dst"]):
                        os.remove(job["dst"])
                except OSError:
                    pass
        self.q.put(("finish", ok, fail))

    def _poll(self):
        try:
            while True:
                kind, *rest = self.q.get_nowait()
                if kind == "status":
                    idx, text = rest
                    try:
                        self.tree.set(str(idx), "status", text)
                    except tk.TclError:
                        pass
                elif kind == "log":
                    pass
                elif kind == "prog":
                    cur, speed = rest
                    if cur is not None:
                        base = self.done_w
                        frac = min(1.0, (base + min(cur, self.cur_dur)) / self.total_w)
                        self.pbar.configure(value=frac * 100)
                        self.v["prog"].set("%d%%" % (frac * 100))
                        el = time.time() - self.job_t0
                        if frac > 0.03:
                            self.v["status"].set("剩余约 %s" % hms(el * (1 - frac) / frac))
                    if speed:
                        self.v["status"].set("速度 %.1fx" % speed)
                elif kind == "finish":
                    ok, fail = rest
                    self.running = False
                    self.btn_start.set_enabled(True)
                    self.btn_cancel.set_enabled(False)
                    txt = "完成：成功 %d 个" % ok
                    if fail:
                        txt += "，失败 %d 个" % fail
                    self.v["status"].set(txt)
                    if not fail:
                        self.pbar.configure(value=100)
                        self.v["prog"].set("100%")
                    messagebox.showinfo("处理结束", txt)
        except queue.Empty:
            pass
        self._poll_next = self.after(120 if self.running else 400, self._poll)

    def on_cancel(self):
        if not self.running:
            return
        self.cancel_flag.set()
        self.v["status"].set("正在中止…")
        if self.proc:
            try:
                self.proc.terminate()
            except Exception:
                pass

    def open_out(self):
        d = self.v["out_dir"].get().strip()
        if not d and self.jobs:
            d = os.path.dirname(self.jobs[0]["dst"])
        if not d and self.files:
            d = os.path.dirname(self.files[0]["path"])
        if d and os.path.isdir(d):
            os.startfile(d)
        else:
            messagebox.showinfo("没有目录", "还没有输出目录。")

    # ---------------- 配置
    def _load_config(self):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        except Exception:
            return
        for k, val in (data.get("vars") or {}).items():
            if k in self.v:
                try:
                    self.v[k].set(val)
                except tk.TclError:
                    pass
        if data.get("task") in TASK_MAP:
            self.cur_task = data["task"]

    def _save_config(self):
        ffdir = self.v["ffdir"].get()
        if in_bundle(ffdir) or ffdir.lower().startswith(tempfile.gettempdir().lower()):
            ffdir = ""
        data = {"task": self.cur_task, "ffdir": ffdir,
                "vars": {k: val.get() for k, val in self.v.items()
                         if k not in ("status", "prog", "ffchip", "ffdir")}}
        try:
            os.makedirs(CONFIG_DIR, exist_ok=True)
            with open(CONFIG_FILE, "w", encoding="utf-8") as fh:
                json.dump(data, fh, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def on_close(self):
        if self.running and not messagebox.askyesno("正在处理", "任务还在跑，确定退出？"):
            return
        self.cancel_flag.set()
        if self.proc:
            try:
                self.proc.terminate()
            except Exception:
                pass
        self._save_config()
        self.destroy()


def main():
    if os.name == "nt":
        try:
            from ctypes import windll
            windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    app = App()
    ico = os.path.join(bundle_dir() or app_dir(), "icon.ico")
    if os.path.isfile(ico):
        try:
            app.iconbitmap(ico)
        except Exception:
            pass
    app.protocol("WM_DELETE_WINDOW", app.on_close)
    app.mainloop()


if __name__ == "__main__":
    main()
