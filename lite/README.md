# 单账号轻量版运行手册

轻量版使用 Python 3.11 虚拟环境和 systemd。实际运行代码在 /opt/liveasr，模型在 /opt/liveasr/models，服务以 liveasr 用户运行。不依赖 Docker、桌面版、PyTorch 或个人 Cookie。首次运行在管理页设置直播间号，时间按上海时区显示。

## 管理网页

在服务器的 80 端口登录。网页按要求使用 HTTP，只在可信网络使用，口令、会话和内容都没有传输加密。登录会话有效期 12 小时，退出后当前浏览器的登录 Cookie 会清除。独立 Nginx 配置只代理本机 Gunicorn，不加载旧站点。浏览器每 10 秒更新状态，支持历史检索、筛选停顿和下载整段 TXT。网页不提供音频播放或下载。

点击「监控设置」可以改房间号、未开播检测间隔、停顿阈值和录音码率。保存到 /var/lib/liveasr-web/settings.json。当前分片继续按原配置录制，目标房间及轮询间隔在下次检测生效，阈值及码率从下个新分片开始生效。未配置房间号时不会发起监控。其他参数默认为 20 秒、2 秒和 32 kbps。

在历史直播中选择已完成的分片，点击「删除记录」并核对房间号与时间后确认。该分片的 MP3、文字、时间轴、元数据和统计将永久删除，其他分片不受影响。录制或转写中的分片不可删除。网页进程只有录音目录的读权限，删除请求通过本机套接字交给独立服务校验和执行。

每小时按北京时间检查 MP3 最后写入时间，超过一个自然月后自动删除，跳过仍在写入的分片。下个月没有对应日期时按该月最后一天计算。TXT、时间轴、统计及分片配置继续保留。可在历史直播列表中下载转写，即使音频已清理。下载正在转写的分片时只包含已经识别的部分。导出格式如下。

```text
[09:00:01] 大家早上好。
（停顿3.1秒）
[09:00:06] 我们继续。
```

## 日常查看

```bash
systemctl status liveasr liveasr-asr liveasr-health.timer liveasr-web liveasr-http liveasr-cleanup.timer --no-pager
cat /var/lib/liveasr/status.json
journalctl -u liveasr -u liveasr-asr -n 30 --no-pager
ls -lth /var/lib/liveasr/recordings/*/
df -h /var/lib/liveasr
```

status.json 中 recording 表示有录音数据写入，offline 表示未开播，unknown 表示查询失败，disk_low 表示空间不足。checking、connecting 和 closed 属于过渡状态。未开播时每 20 秒检测，查询失败等待 15、30、60 秒再试。匿名会话由访问直播间时自动建立，检测失败后重新建立，不持久化。优先用独立音轨，其次用 FLV 和 HLS。持续 25 秒没有音频增长则重新连接。

## 复盘

用 SFTP 下载 /var/lib/liveasr/recordings/ 下按开录日期组织的文件。跨午夜不会强制切断，重连后生成新分片。文件名时间为打开流的本地时间，与平台实际播出时刻可能相差数秒。

| 后缀 | 内容 |
|---|---|
| .mp3 | 16 kHz 单声道、32 kbps，每小时约 14.4 MB |
| .txt | 带时间的中文转写及 ≥2 秒的无人声间隔 |
| .jsonl | 逐条语音和停顿，start/end 为相对该段音频的秒数，duration 为时长，time 为估算墙钟时间 |
| .summary.json | 分片处理结束后生成，包含音频秒数、停顿次数、累计和最长停顿秒数 |

停顿基于 Silero VAD，包含开头和结尾的无人声时段。不区分主播、嘉宾及其他人声，背景音乐和噪声可能影响结果。断线间隙没有音频，不能计入停顿。语音按段出字，较长停顿会在后续检测到语音或分片结束后落盘。原始音频可用来核对识别误差。

## 运维

录音与识别是独立进程。识别进程重启后从磁盘回放没有完成标记的分片，重新生成对应 TXT 和 JSONL，追赶时短暂增加 CPU 用量。不要直接编辑正在生成的文件。服务异常退出时由 systemd 重启。每分钟检查运行中的服务，录音状态超过 360 秒未更新或识别心跳超过 180 秒未更新时重启对应进程。保留 2 GiB 磁盘空间，达到阈值暂停录音，每 5 分钟重新检查，不会提前删除保留期内的文件。

```bash
# 只重启识别，录音继续
systemctl restart liveasr-asr
# 暂停录音，让识别完成末段
systemctl stop liveasr
# 恢复监控
systemctl start liveasr liveasr-asr liveasr-health.timer
```

## 迁移

将 lite/ 和 douyin_asr/ 放在 /opt/liveasr/，创建同名的 liveasr 系统用户和组，授予该用户 /var/lib/liveasr 的读写权限。使用 Python 3.11 在 /opt/liveasr/venv 建虚拟环境，安装 lite/requirements.txt。将以下模型复制至 /opt/liveasr/models，核对 SHA256。模型没有打包进源码。

- csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17 的 model.int8.onnx，c71f0ce00bec95b07744e116345e33d8cbbe08cef896382cf907bf4b51a2cd51
- 同一模型的 tokens.txt，f449eb28dc567533d7fa59be34e2abca8784f771850c78a47fb731a31429a1dc
- pengzhendong/silero-vad 的 silero_vad.onnx，2623a2953f6ff3d2c1e61740c6cdb7168133479b267dfef114a4a3cc5bdd788f

以 root 管理应用代码和服务文件。将 lite/ 下的 .service、.socket 和 .timer 文件复制至 /etc/systemd/system/，执行 systemctl daemon-reload 后启用并启动 liveasr、liveasr-asr、liveasr-health.timer。不要和 Docker 版同时监控同一账号。


## 部署网页与清理任务

需要独立的 asrweb 系统用户，主组为 liveasr。/var/lib/liveasr 归 liveasr:liveasr，目录权限 0750。/var/lib/liveasr-web 归 asrweb:liveasr，权限 0750。安装 Nginx，创建 /var/log/liveasr 和 /etc/liveasr，复制 lite/nginx.conf 到 /etc/liveasr/nginx.conf。系统默认的 Nginx 服务应保持停用，避免占用 80 端口。

在服务器上用 root 生成独立的随机管理口令和会话密钥，保管好命令输出。更换口令时先备份旧 web.env 到受保护位置，再创建新文件。重启 liveasr-web 后旧会话会失效。

```bash
/opt/liveasr/venv/bin/python - <<'PY'
import hashlib, os, secrets
os.umask(0o077)
password = secrets.token_urlsafe(21)
with open("/etc/liveasr/web.env", "x") as f:
    print("SECRET_KEY=" + secrets.token_hex(32), file=f)
    print("LOGIN_HASH=" + hashlib.sha256(password.encode()).hexdigest(), file=f)
print(password)
PY
nginx -t -c /etc/liveasr/nginx.conf
systemctl daemon-reload
systemctl enable liveasr-delete.socket liveasr-web liveasr-http liveasr-cleanup.timer
systemctl start liveasr-delete.socket liveasr-web liveasr-http liveasr-cleanup.timer
```

## 自动评分

启用 `liveasr-score.service` 后，在管理页打开「评分设置」填写 OpenAI 兼容接口地址、模型、思考档位、技能提示词和微信短评模板。密钥和提示词保存在服务器的评分配置中，勿提交到 Git。测试连接使用合成文本，评分时才会将该场转写发给所配置的模型服务。

同一房间的下一个分片如果在上个分片结束后一小时内开始，就归入原场次。当前监控房间确认下播满一分钟且转写全部完成后会自动评分。当前已下播时可以提前发起预评分。如果一小时内复播增加了分片，再次下播满一分钟并完成转写后会按合并场次重评。超过一小时复播算新场。旧结果按输入和配置版本留存。该服务默认使用北京时间。

模型一次接收完整的口播和停顿时间轴，并按配置的微信模板直接输出纯文本。网页和邮件使用同一份正文，分数和证据由模型按提示词判断。应用不截断口播，也不向 API 传输出 token 上限。实际可用上下文和生成长度由所选模型服务决定。使用 DeepSeek 官方服务时，填写 `https://api.deepseek.com`、`deepseek-flash` 和官方 API Key。模型达到输出上限时会进入待复核。修改设置后可点击「开始评分」重新提交。

「停止评分」会停止当前场次的排队、请求或重试，并暂停该场自动评分，直到手动点击「开始评分」。已保存的报告、录音和转写仍可查看。

评分由独立进程执行。模型连接使用 45 秒连接超时，流式响应相邻数据块的读取等待默认 900 秒。限流、暂时性故障和连接超时会退避重试，保留任务状态。首试失败后最多自动重试 3 次，之后可人工复核或重新评分。服务状态可用 `systemctl status liveasr-score` 查看。

微信模板支持占位符 `{date}`、`{duration}`、`{total}`、`{professional}`、`{richness}`、`{continuity}`、`{highlight}`、`{losses}` 和 `{advice}`。时长按录制覆盖计，采集中断的空档不会计为主播停顿。

## 评分邮件

在评分目录中创建私有文件 `mail.private.json`，设置 `enabled`、`host`、`port`、`from`、`to`、`password` 和 `dashboard`。用 SMTP over TLS，设文件权限为 0600，所有者为 asrweb。启动 `liveasr-score-mail.timer` 后每 30 秒检查已评分记录。可选 `since` 为 Unix 秒，用于跳过旧任务。邮件使用评分时的纯文本短评，主题按北京时间显示开播时间，链接会打开对应评分版本。投递失败独立重试，不会重新打分。邮箱地址及授权码只留在服务器配置。
