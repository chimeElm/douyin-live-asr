<div align="center">

# DouyinLiveASR

抖音直播录音与语音转写，支持 **Windows 桌面端**和 **Linux 服务端**。

Windows 提供实时转写和录音界面。Linux 轻量版可在后台监控开播，提供 Web 管理页，并在下播后自动评分。

[![Python](https://img.shields.io/badge/Python-3.10+-blue.svg)](https://www.python.org/downloads/)
[![License](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Platform](https://img.shields.io/badge/Platform-Windows%20%7C%20Linux-lightgrey.svg)]()
[![ASR](https://img.shields.io/badge/ASR-Paraformer--zh--streaming-purple.svg)](https://github.com/modelscope/FunASR)
[![UI](https://img.shields.io/badge/UI-PySide6-blueviolet.svg)](https://doc.qt.io/qtforpython-6/)

</div>

---

## 双端使用

| 版本 | 功能 | 入口 |
| --- | --- | --- |
| Windows 桌面端 | PySide6 界面、Paraformer 实时中文转写、停顿标记和可选 MP3 录音 | [桌面端快速开始](#快速开始) |
| Linux 轻量服务端 | systemd 常驻、自动录音、SenseVoice 转写、Silero VAD 停顿统计、Web 管理、自动评分和可选邮件通知 | [Linux 轻量版运行手册](lite/README.md) |

Linux 也提供 [Docker Compose 命令行部署](LINUX.md)，适合只需常驻录音和转写的场景。Web 和自动评分使用上表中的 systemd 轻量版。

## Linux 监控与自动评分架构

```mermaid
flowchart TD
    Live["抖音直播间"] --> Rec["监控与录音 · liveasr"]
    Rec -->|"写入开播、下播与录制状态"| State["status.json"]
    Rec -->|"持续写入音频分片"| Audio["MP3 分片"]
    Audio -->|"读取录音"| ASR["转写 · liveasr-asr"]
    State -->|"识别分片是否仍在写入"| ASR
    ASR -->|"持续写入"| Text["TXT 转写与 JSONL 时间轴"]
    ASR -->|"转写完成后写入"| Done["分片 summary.json"]
    State -->|"轮询下播状态"| Score["评分 · liveasr-score"]
    Done -->|"轮询转写完成标记"| Score
    Text -->|"读取整场时间轴"| Score
    Score -->|"提交完整精简时间轴，超预算时分块"| Model["OpenAI 兼容大模型"]
    Model -->|"返回结构化评估"| Score
    Score -->|"校验原文证据和分数，保存进度与报告"| Result["评分任务与报告"]
    State --> Web["Web 管理页"]
    Text --> Web
    Result -->|"轮询并展示"| Web
    Web -->|"复制纯文本"| Copy["微信短评"]
    Result -->|"定时扫描已完成报告"| Mail["邮件通知服务"]
    Mail -->|"SMTP 发送短评"| Inbox["收件箱"]
```

- **监控如何通知评分**。录音进程写入 `status.json`，转写进程在分片转写结束后写入 `summary.json`。评分进程轮询这两类文件，确认下播满 1 分钟且整场分片转写完成后自动提交。模型暂时不可用时，评分任务会保留进度并退避重试。
- **复播如何处理**。同一房间在 1 小时内复播，新增分片归并到原场次，下次下播后用合并的转写重评。超过 1 小时复播算新场。两次录制间的缺失音频不计入主播停顿。
- **「审阅第 1/2 块」是什么意思**。评分会保留完整口播，将时间轴压成「证据编号、时刻、原话或停顿」。预算内一次提交整场，超出预算才分批提取证据。第 1/2 块表示正在审阅第一批内容，最终仍只有一份整场评分。评分分块和录音分片各自独立。
- **评分如何通知用户**。管理页读取已保存的任务与报告，提供明细和微信短评的一键复制。配置 SMTP 后，邮件服务会定时检查已完成报告并发送短评。

直播间号、服务凭据、评分提示词、邮件配置及直播数据在部署环境中维护，勿提交到 Git。

## 目录

- [双端使用](#双端使用)
- [Linux 监控与自动评分架构](#linux-监控与自动评分架构)
- [功能特性](#功能特性)
- [快速开始](#快速开始)
- [使用说明](#使用说明)
- [项目结构](#项目结构)
- [稳定性设计](#稳定性设计)
- [免责声明](#免责声明)
- [许可证与致谢](#许可证与致谢)

---

## 功能特性

| 能力 | 说明 |
| --- | --- |
| 直播间选择 | 支持 `live.douyin.com/{房间号或抖音号}`、`v.douyin.com/短链`、`douyin.com/user/主页` |
| 实时转写 | Paraformer-zh-streaming 流式模型，600ms 一个推理块，边拉流边出字 |
| 双区展示 | 左侧「流式输出」逐块实时显示；右侧「拼接结果」按静音切句成完整句子 |
| 停顿标记 | 可选：静音超过阈值（默认 2s，可调，最小 1s）时插入 `（停顿xx秒）` |
| 标点恢复 | 可选：成句后由轻量模型 `ct-punc-c`（约 200MB）补全标点 |
| 时间线开关 | 可选择输出是否带 `[HH:MM:SS]` 时间戳 |
| MP3 落盘 | 可开关；按"一次拉流会话"分片，如 `主播_20260811_153000_seg001.mp3` |
| 字幕落盘 | 每会话保存 `*_transcript.txt`，录制中每 60s 自动保存一次 |
| 积压监控 | 状态栏实时显示待处理音频块数，直观提示处理是否跟得上直播 |
| 自愈机制 | 拉流 URL 过期/断流后自动重取新地址续录；未开播循环检测、开播即录 |
| 风控缓解 | 内置 `a_bogus` 动态签名；可配置抖音 Cookie 与检测间隔降低风控概率 |

---

## 快速开始

### 环境要求

- Python 3.10+

### 安装

```bash
# 1. 安装 CPU 版 PyTorch（已有 GPU 版可跳过）
pip install torch torchaudio --index-url https://download.pytorch.org/whl/cpu

# 2. 安装其余依赖
pip install -r requirements.txt
```

首次运行会自动下载模型：

| 模型 | 用途 | 大小 |
| --- | --- | --- |
| `paraformer-zh-streaming` | 流式语音识别 | ~880MB |
| `ct-punc-c` | 标点恢复（可选） | ~200MB |

### 运行

```bash
python main.py
```

---

## 使用说明

1. 粘贴直播间链接（支持 `live.douyin.com/xxx`、`v.douyin.com/xxx`、用户主页）。
2. （可选）频繁触发风控时，在「抖音 Cookie」填入浏览器中的抖音 Cookie（含 `ttwid`）。
3. 点击「开始」，等待模型加载后自动进入：检测 → 开播即录 + 转写。
4. 点击「停止」结束，字幕与 MP3 保存在设置的目录中（界面可一键「打开目录」）。

常用设置项：

| 设置 | 说明 |
| --- | --- |
| 优先 HLS | 网络抖动较多时勾选，HLS 分片可重试、更稳定（默认 FLV 低延迟） |
| 保存 MP3 | 关闭后仅做实时转写，不落盘音频 |
| 停顿检测 / 停顿阈值 | 静音超过阈值时在拼接结果插入 `（停顿xx秒）` |
| 显示时间戳 | 转写输出与字幕是否带 `[HH:MM:SS]` 时间线 |
| 检测间隔 | 未开播时的轮询间隔（防风控，最小 15s） |

---

## 项目结构

```
douyin-live-asr/
├── main.py                     # 桌面入口
├── server.py                   # 后台入口
├── compose.yaml                # Linux CPU 部署
├── requirements.txt            # 依赖声明
├── douyin_asr/
│   ├── config.py               # 配置读写（~/.douyin_live_asr/config.json）
│   ├── utils.py                # 日志、文件名清洗等工具
│   ├── stream/
│   │   ├── ab_sign.py          # 抖音 a_bogus 签名算法（vendored，MIT，源自 streamget）
│   │   └── fetcher.py          # 抖音流地址获取（httpx，web/app 两路 API + 风控处理）
│   ├── capture.py              # PyAV 拉流解码 → 16k 单声道 s16 PCM
│   ├── recorder.py             # PCM → MP3 分片录制（av 编码，wav 自动回退）
│   ├── transcriber.py          # funasr 流式转写 + 标点恢复
│   ├── monitor.py              # 监控轮询、录音、转写和断流重连
│   ├── pipeline.py             # 桌面端 QThread 适配器
│   └── ui/
│       └── main_window.py      # PySide6 主界面
```

---

## 稳定性设计

参考 [StreamCap](https://github.com/ihmily/StreamCap) 的思路：

1. **循环监控**：默认每 60s 检测一次直播状态，未开播不拉流。
2. **开播即录**：检测到开播后立即获取带签名的拉流地址开始录制。
3. **断流重连**：抖音拉流地址有效期仅数分钟；解码端连续无音频数据即判定断流，随后重新请求全新地址并开启新分片，全程无需人工干预。
4. **限频防风控**：两次检测之间强制间隔，避免高频请求；检测失败时指数退避。

---

## 免责声明

本项目仅用于个人学习与研究。请遵守抖音平台服务条款及相关法律法规，
不要将本项目用于未经授权的下载、传播或商业用途。由此产生的任何法律风险由使用者自行承担。

---

## 许可证与致谢

- 本项目基于 [MIT License](LICENSE) 开源。
- 抖音 `a_bogus` 签名算法实现来自 [ihmily/streamget](https://github.com/ihmily/streamget)（MIT License）。
- 流式识别模型：[FunASR - paraformer-zh-streaming](https://github.com/modelscope/FunASR)。
