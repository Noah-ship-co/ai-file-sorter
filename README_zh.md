[English](README.md) | [中文](README_zh.md)

# 本地 AI 文件整理器

这是一个面向本地文件整理的 Python CLI 项目。当前主线是：

- 文档：提取 `.txt`、`.pdf`、`.docx` 文本后交给本地 Ollama 文本模型分类。
- 图片：使用本地 Ollama 视觉模型观察图片内容并分类。
- 画像：使用 PaddleOCR 重型 OCR、图片质量检测、敏感信息检测、重复指纹生成文件画像。
- 检索：使用本地 embedding + FAISS 做语义检索。
- 输出：保存 SQLite 数据库，并生成 CSV、JSONL 和按类别分组的详情文件。
- 整理：先生成可检查的整理计划，再按计划复制或移动到分类目录。
- 决策：融合分类、OCR、敏感风险、图片质量、重复关系，生成可解释整理决策。
- 复核：生成人工复核队列，支持手动修改计划和记录反馈。
- 增量：支持缓存命中、运行记录、失败任务重试和持久化语义索引。
- 应用化：提供本机 Web 工作台、策略配置、路径白名单和本地加密保险箱。
- 自动化：支持目录监听，新增文件稳定后自动进入扫描或整理计划流程。
- 扩展格式：支持 Excel、CSV/TSV、PPTX、压缩包项目画像、音视频元数据和常见代码文件。

## 本地模型

默认模型：只需要本机拥有ollama的文本和视觉模型即可,下面配置模型仅为该项目所使用的模型

- 文本模型：`qwen2.5:7b`
- 视觉模型：`qwen2.5vl:3b`

启动 Ollama：

```powershell
.\scripts\start_ollama.ps1
```

如果需要手动下载模型：

```powershell
D:\local_ai\ollama\standalone\ollama.exe pull qwen2.5:7b
D:\local_ai\ollama\standalone\ollama.exe pull qwen2.5vl:3b
```

## 本地工作台和策略

## 本地桌面 GUI

如果用户不熟悉 Python 命令，可以直接双击根目录的：

```text
start_gui.bat
```

也可以在 PowerShell 中运行：

```powershell
.\scripts\start_gui.ps1
```

桌面窗口支持：

- 选择待整理目录、结果输出目录和实际分类目录
- 一键环境诊断
- 一键扫描分类
- 一键生成整理计划
- 一键应用整理计划，默认先进入暂存区
- 启动并打开本地 Web 工作台
- 打开结果目录、分类目录和项目目录
- 查看实时运行日志

这个 GUI 只是把项目现有命令封装成按钮，底层仍然使用同一套 OCR、视觉模型、分类、复核和整理逻辑。

启动本机 Web 工作台：

```powershell
python doc_manager\main.py serve --host 127.0.0.1 --port 8765
```

浏览器打开：

```text
http://127.0.0.1:8765
```

工作台提供：

- 文件数量、复核数量、风险数量和缓存数量概览
- 最近任务
- 最近文件
- 主要类别统计
- 语义搜索
- 最新审计报告查看
- 整理计划预览
- 复核项编辑
- 批量确认
- 监听事件查看
- 反馈偏好统计

服务默认只监听 `127.0.0.1`，不会对局域网开放。

策略文件：

```text
config/policies.json
```

查看策略：

```powershell
python doc_manager\main.py policy show
```

加入允许访问的根目录：

```powershell
python doc_manager\main.py policy add-root --root "D:\待导入文件"
python doc_manager\main.py policy add-root --root "D:\整理后文件"
```

修改策略项：

```powershell
python doc_manager\main.py policy set --key classification.min_confidence --value 0.8
python doc_manager\main.py policy set --key security.allow_move --value false
```

环境诊断：

```powershell
python doc_manager\main.py doctor
```

工作台也提供“诊断”页，可以查看核心 Python 依赖、Ollama、OCR、ffprobe、数据库和允许根目录状态。

敏感信息上下文复核：

```powershell
python doc_manager\main.py policy set --key classification.sensitive_context_review --value true
python doc_manager\main.py policy set --key classification.sensitive_review_model --value qwen2.5:7b
```

系统会先用规则命中身份证号、手机号、银行卡、密钥、病历、工资等候选风险，再用本地文本模型判断这些命中是“真实敏感信息、测试数据、代码示例、公开模板还是误报”。如果本地模型不可用，会保留规则结果作为兜底。

## 本地加密保险箱

加密文件：

```powershell
python doc_manager\main.py vault encrypt "D:\file exchange\secret.pdf" --password "你的密码"
```

指定保险箱输出目录：

```powershell
python doc_manager\main.py vault encrypt "D:\file exchange\secret.pdf" --password "你的密码" --output-dir "D:\file exchange\vault"
```

加密后删除原文件：

```powershell
python doc_manager\main.py vault encrypt "D:\file exchange\secret.pdf" --password "你的密码" --delete-original
```

解密：

```powershell
python doc_manager\main.py vault decrypt "D:\file exchange\vault\secret.pdf.vault" --password "你的密码" --output-dir "D:\file exchange\restored"
```

保险箱使用 `cryptography` 的 Fernet 加密，并用 `PBKDF2HMAC-SHA256` 从密码派生密钥。加密和解密路径会经过 `config/policies.json` 的 `allowed_roots` 检查。

## 扫描分类

```powershell
cd "D:\file exchange"
python doc_manager\main.py scan "D:\待导入文件" --output "D:\分类结果"
```

默认会先生成文件画像，再分类。图片和扫描 PDF 会尝试使用重型 OCR：

```powershell
python doc_manager\main.py scan "D:\待导入文件" --output "D:\分类结果" --ocr-engine auto
```

重复扫描同一目录时建议启用增量缓存：

```powershell
python doc_manager\main.py scan "D:\待导入文件" --output "D:\分类结果" --ocr-engine auto --incremental
```

## 目录监听

监听下载目录、微信文件目录或扫描仪输出目录：

```powershell
python doc_manager\main.py watch --root "D:\Downloads" --root "D:\WeChat Files" --output "D:\分类结果" --classified-output "D:\整理后文件"
```

监听到新增文件后，默认会在文件稳定后自动执行 `plan --incremental`。如果只想自动扫描入库：

```powershell
python doc_manager\main.py watch --root "D:\Downloads" --action scan --output "D:\分类结果"
```

PowerShell 启动脚本：

```powershell
.\scripts\start_watch.ps1 -Roots "D:\Downloads","D:\WeChat Files" -Output "D:\分类结果" -ClassifiedOutput "D:\整理后文件"
```

监听状态会写入：

```text
watch_state.json
watch_events.jsonl
```

可以指定模型：

```powershell
python doc_manager\main.py scan "D:\待导入文件" --llm-model qwen2.5:7b --vision-model qwen2.5vl:3b
```

OCR 引擎可选：

- `auto`：依次尝试 PaddleOCR-VL、PP-StructureV3、PP-OCRv5。
- `paddleocr_vl`：复杂文档视觉语言解析。
- `pp_structure_v3`：版面、表格、公式、印章等结构化解析。
- `pp_ocr_v5`：通用高精度 OCR。
- `none`：跳过 OCR，仅用于快速测试。

视频理解可选：

```powershell
python doc_manager\main.py scan "D:\待导入文件" --video-analysis keyframes
python doc_manager\main.py scan "D:\待导入文件" --video-analysis full
```

- `off` / `metadata`：只使用视频文件名、大小、编码、时长、分辨率等元数据。
- `keyframes`：使用 `ffmpeg` 抽取关键帧，并交给本地视觉模型识别画面内容。
- `full`：在关键帧识别基础上，尝试使用本地 `faster-whisper` 做音频转写。
- 关键帧默认按视频时长抽取代表帧，例如开头、中段和结尾；读取时长失败时自动回退到固定间隔抽帧。

可调环境变量：

```powershell
$env:AI_SORTER_VIDEO_FRAMES="4"
$env:AI_SORTER_VIDEO_FRAME_INTERVAL="30"
$env:AI_SORTER_WHISPER_MODEL="base"
$env:AI_SORTER_WHISPER_LANGUAGE="zh"
$env:AI_SORTER_AUDIO_MAX_SECONDS="600"
```

如果没有安装 `ffmpeg`，系统会自动退回元数据识别；如果没有安装 `faster-whisper`，`full` 模式会跳过音频转写但保留关键帧识别。

也可以把默认视频策略写入配置：

```powershell
python doc_manager\main.py policy set --key video_analysis.mode --value keyframes
python doc_manager\main.py policy set --key video_analysis.frame_count --value 4
python doc_manager\main.py policy set --key video_analysis.audio_max_seconds --value 600
```

输出字段包括：

- 内容类型
- 一级分类
- 二级分类
- 标签
- 建议路径
- 置信度
- 分类原因
- 敏感风险
- OCR 状态和 OCR 置信度

## 文件画像

只生成画像和分析报告，不做分类：

```powershell
python doc_manager\main.py profile "D:\待导入文件" --output "D:\分类结果" --ocr-engine auto
```

画像输出：

- `file_profiles.jsonl`
- `profile_report.csv`
- `ocr_report.csv`
- `sensitive_report.csv`
- `duplicate_report.csv`
- `image_quality_report.csv`

画像内容包括：

- 原生文本和 OCR 文本
- OCR 引擎、状态、置信度和错误信息
- 图片尺寸、亮度、模糊度、质量问题
- SHA-256 和图片感知指纹
- 身份证、手机号、银行卡、邮箱、密钥、私钥、合同、发票、病历等敏感风险

## 支持格式

文档：

- `.txt`
- `.pdf`
- `.docx`
- `.xlsx`
- `.xlsm`
- `.csv`
- `.tsv`
- `.pptx`

代码：

- `.py`
- `.js`
- `.ts`
- `.java`
- `.go`
- `.rs`
- `.cpp`
- `.cs`
- `.sql`
- `.html`
- `.css`
- `.json`
- `.yaml`
- `.md`
- `.ps1`

压缩包和媒体元数据：

- `.zip`
- `.7z`
- `.rar`
- `.mp3`
- `.wav`
- `.flac`
- `.m4a`
- `.mp4`
- `.mov`
- `.mkv`
- `.avi`
- `.webm`

图片：

- `.jpg`
- `.jpeg`
- `.png`
- `.webp`
- `.bmp`
- `.gif`
- `.tif`
- `.tiff`

## 语义检索

```powershell
python doc_manager\main.py search "发票金额" --limit 10
```

图片会把视觉模型生成的类型、分类、标签和原因写入检索块，因此也能被语义搜索命中。

支持按风险、策略、类别、扩展名、OCR 状态过滤：

```powershell
python doc_manager\main.py search "合同" --risk critical
python doc_manager\main.py search "发票" --policy review --category 财务票据
python doc_manager\main.py search "低质量图片" --quality low
python doc_manager\main.py search "课堂笔记" --ext pdf --review
```

## 生成整理目录

推荐先生成计划，再执行复制或移动。

生成计划：

```powershell
python doc_manager\main.py plan "D:\待导入文件" --output "D:\分类结果" --classified-output "D:\整理后文件"
```

增量生成计划：

```powershell
python doc_manager\main.py plan "D:\待导入文件" --output "D:\分类结果" --classified-output "D:\整理后文件" --incremental
```

计划文件：

- `D:\分类结果\sort_plan.jsonl`
- `D:\分类结果\sort_plan.csv`

默认规则：

- `confidence >= 0.70` 且模型结果可靠：进入 `一级分类\二级分类`
- `risk_level` 为 `high` 或 `critical`：进入 `_安全隔离区`
- 完全重复或近似重复：进入 `_重复文件`
- 低质量图片：进入 `_低质量文件`
- OCR 失败且需要重扫：进入 `_需重新扫描`
- 版本序列文件：进入 `_版本归档`
- 低置信度或兜底结果：进入 `_待确认`
- 目标文件重名：自动追加短 hash，避免覆盖

整理计划会包含：

- `decision_id`
- `target_policy`
- `review_required`
- `relation_type`
- `relation_group_id`
- `duplicate_policy`
- `evidence`
- `conflicts`

执行复制：

```powershell
python doc_manager\main.py apply "D:\分类结果\sort_plan.jsonl"
```

执行移动：

```powershell
python doc_manager\main.py apply "D:\分类结果\sort_plan.jsonl" --move
```

回滚上一次执行：

```powershell
python doc_manager\main.py undo "D:\分类结果\apply_report.jsonl"
```

执行报告：

- `D:\分类结果\apply_report.jsonl`
- `D:\分类结果\apply_report.csv`

回滚报告：

- `D:\分类结果\undo_report.jsonl`
- `D:\分类结果\undo_report.csv`

## 人工复核

从整理计划生成复核队列：

```powershell
python doc_manager\main.py review "D:\分类结果\sort_plan.jsonl"
```

输出：

- `review_plan.jsonl`
- `review_plan.csv`
- `review_summary.md`

手动修改某个文件的整理决策：

```powershell
python doc_manager\main.py edit-decision "D:\分类结果\sort_plan.jsonl" --source "note.txt" --category "学习资料" --subcategory "机器学习"
```

保存用户反馈：

```powershell
python doc_manager\main.py feedback --source "D:\待整理\note.txt" --category "学习资料" --subcategory "机器学习"
```

管理类别别名：

```powershell
python doc_manager\main.py categories alias --alias "课程" --category "学习资料" --subcategory "课程资料"
python doc_manager\main.py categories list
```

生成审计报告：

```powershell
python doc_manager\main.py audit --output "D:\分类结果"
```

输出：

- `audit_report.md`
- `risk_audit.csv`
- `review_required.csv`
- `low_confidence.csv`

## 增量缓存和任务

查看缓存：

```powershell
python doc_manager\main.py cache status
```

清空缓存：

```powershell
python doc_manager\main.py cache clear
```

查看运行记录：

```powershell
python doc_manager\main.py jobs list
```

查看失败任务：

```powershell
python doc_manager\main.py jobs failed
```

重试失败任务：

```powershell
python doc_manager\main.py retry-failed --output "D:\分类结果" --ocr-engine auto
```

每次 `scan`、`plan`、`retry-failed` 会生成：

- `run_report.md`
- `failed_tasks.csv`
- `cache_report.csv`

## 持久化语义索引

构建 FAISS 索引：

```powershell
python doc_manager\main.py index build
```

查看索引状态：

```powershell
python doc_manager\main.py index status
```

使用持久化索引搜索：

```powershell
python doc_manager\main.py search "合同" --use-index
```

## 私有化部署

本机工作台：

```powershell
.\scripts\start_workbench.ps1 -HostName 127.0.0.1 -Port 8765
```

可信内网工作台：

```powershell
.\scripts\start_workbench.ps1 -HostName 0.0.0.0 -Port 8765
```

本地打包：

```powershell
.\scripts\package_local.ps1
```

后台队列：

```powershell
python doc_manager\main.py queue add --job-action index-build --interval-minutes 1440 --priority 70 --max-attempts 3 --retry-delay-seconds 600
python doc_manager\main.py queue add --job-action retry-failed --interval-minutes 120 --priority 80 --max-attempts 5 --retry-delay-seconds 300
python doc_manager\main.py queue list
python doc_manager\main.py queue history
python doc_manager\main.py queue update --job-id 任务ID --queue-action pause
python doc_manager\main.py queue update --job-id 任务ID --queue-action resume
python doc_manager\main.py queue update --job-id 任务ID --queue-action run-now
python doc_manager\main.py queue update --job-id 任务ID --queue-action delete
.\scripts\start_scheduler.ps1
```

工作台的“队列”页也提供优先级、最大尝试次数、失败重试延迟、立即运行、暂停/恢复、删除和历史记录。
后台调度器会写入 `data\scheduler_lock.json` 和 `data\scheduler_heartbeat.json`，用于避免多个调度器重复执行同一队列；工作台队列页会显示最近心跳。

工作台文件预览：

- 计划页和文件页提供“预览”按钮。
- 计划页支持勾选多条计划、确认选中、确认全部，以及把选中计划批量拖拽到目标类别。
- 图片和 PDF 使用浏览器原生预览。
- 文本、代码、Office、表格、PPT、压缩包和音视频文件使用本地提取器生成内容摘录或元数据摘要。
- 预览接口同样受 `allowed_roots` 和访问令牌保护。

个人偏好备份与迁移：

```powershell
python doc_manager\main.py preferences export --path "D:\file exchange\classification_results\preferences_export.json"
python doc_manager\main.py preferences import --path "D:\file exchange\classification_results\preferences_export.json"
```

导出的 JSON 包含用户修正记录、类别偏好摘要和扩展名偏好摘要，可用于重装、换电脑或迁移到 NAS 部署。

同样的能力也可以在工作台左侧“反馈偏好”区域完成：填写导出/导入路径后点击按钮即可。

Windows 自启动：

```powershell
.\scripts\install_windows_tasks.ps1 -ProjectRoot "D:\file exchange"
```

局域网访问令牌：

```powershell
python doc_manager\main.py policy set --key server.access_token --value "替换为你的长随机令牌"
```

令牌启用后，工作台右上角可以填写并保存访问令牌；浏览器会把令牌保存在本地存储中，并自动附加到后续 API 请求。

部署参考见：

```text
deploy\README.md
deploy\docker-compose.yml
deploy\access-control.md
deploy\nas\README.md
```
