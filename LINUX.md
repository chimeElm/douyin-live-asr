# 单账号直播监控 · Linux

使用私有环境变量 ASR_URL 或 --url 参数指定直播间。只保存音频和中文转写，适合复盘话术和停顿。不会保存视频、弹幕或观众指标。服务不开放网络端口，也不读取桌面版配置。

## Docker Compose（Linux x86-64，CPU）

在已安装 Docker Engine 和 Compose 插件的主机上解压部署包，进入包含 compose.yaml 的目录。使用有 Docker 权限的普通用户运行以下命令。首次构建需要联网下载 Python、PyTorch 等依赖，首次转写会下载模型。

```bash
mkdir -p recordings models
printf 'ASR_UID=%s\nASR_GID=%s\n' "$(id -u)" "$(id -g)" > .env
read -rp "直播间完整链接 " ASR_URL
printf 'ASR_URL=%s\n' "$ASR_URL" >> .env
docker compose build
docker compose run --rm monitor --check
docker compose up -d
docker compose logs -f --tail 50 monitor
```

仅在新部署目录创建上述 .env。已有 .env 时请将 ASR_UID、ASR_GID 和 ASR_URL 加入原文件并保留其他设置。容器内用户应能写入 recordings 和 models。默认 UID 和 GID 都是 1000。容器时区为 Asia/Shanghai。

检查命令只查询一次状态。看到主播名和“直播中”或“未开播”表示本次状态查询正常。查询失败返回非零退出码，不能据此判断下播。实际录音需要直播中且能访问音频 CDN。日志中看到“正在录音”后，检查 recordings 中的文件是否持续增长，首个写入缓冲可能要等数十秒。使用 Ctrl+C 退出日志查看不会停止后台服务。

```bash
docker compose ps
ls -lh recordings
docker compose restart monitor
docker compose down
```

最后两行分别用于重启和停止，按需单独执行。服务配置了 unless-stopped，主机重启后需要 Docker 守护进程自动启动。更新代码后用 docker compose up -d --build。请只运行一个实例。

## 工作方式

- 立即检测，未开播每 30 秒轮询一次，发现开播后开始录音。可能错过轮询和连接期间的开头。检测异常按 15、30、60 秒退避，随后每 60 秒重试。正常访问直播页获得匿名访客会话，保存在内存里，失败后重新建立。无需手动提供 Cookie。平台限制、验证或网络故障仍可能导致漏录。
- 录音放在 recordings/主播_日期_时间_seg001.mp3。编码器不可用时尝试 WAV。断流会重新查询地址，仍在直播则续写新分片，分片之间可能有空缺。下播后自动等待下一场。文件不会自动清理，定期检查磁盘剩余容量。
- 字幕放在同名前缀的 _transcript.txt，每约 60 秒保存已切出的句子，分片结束时补写最后一句。时间是采集端当地时间。系统停止时尽量等待缓存处理完毕，强制关机会丢失未保存的部分。
- 录音与转写并行。模型缓存和轮转日志保存在 models/ 下。模型加载失败时继续录音，检查日志和网络后重启以恢复转写。最多缓存约 5 分钟待识别的音频，超过容量时跳过新到的转写块。若分片结束时模型还未加载完成，该分片可能只有录音。
- 只需录音时，在 compose.yaml 的 monitor 下与 build 同级加入 `command: ["--record-only"]`，再执行 docker compose up -d。房间地址只在本机 .env 中填写，间隔最低 15 秒。

## 不使用容器

使用 Linux x86-64、Python 3.12 和独立虚拟环境。Debian 系统需要安装对应的 venv 支持、build-essential、libgomp1、libsndfile1、ca-certificates。以下命令在项目根目录运行。

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements-linux.txt
read -rp "直播间完整链接 " ASR_URL
export ASR_URL
.venv/bin/python server.py --check
TZ=Asia/Shanghai .venv/bin/python server.py --save-dir ./recordings
```

前台模式可用 Ctrl+C 或 SIGTERM 停止。仅录音或检查时可只安装 httpx、av、numpy，运行 server.py --record-only 或 server.py --check。离线测试命令为 `.venv/bin/python -m unittest discover -s tests -v`。
