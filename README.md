[English](README.md) | [中文](README_zh.md)

# Local AI File Sorter

Local AI File Sorter is a privacy-first Python project for scanning, profiling, classifying, searching, reviewing, and organizing local files with local AI models.

The project is designed to keep data on your own machine. It can use local Ollama text and vision models, OCR, SQLite, FAISS semantic search, review queues, policy controls, and a local desktop/Web workbench.

## Features

- **Document classification**: extracts text from `.txt`, `.pdf`, `.docx`, spreadsheets, presentations, and common code files, then classifies them with a local Ollama text model.
- **Image classification**: uses a local Ollama vision model to understand image content and assign categories.
- **File profiling**: builds file profiles with OCR results, image quality checks, sensitive information detection, duplicate fingerprints, and metadata.
- **Semantic search**: uses local embeddings and FAISS to search files by meaning.
- **Safe organization workflow**: generates an auditable sort plan before copying or moving files.
- **Explainable decisions**: combines model classification, OCR, sensitive-risk signals, image quality, duplicates, and confidence scores.
- **Human review**: creates review queues, supports manual decision edits, and records user feedback.
- **Incremental processing**: supports cache hits, run reports, failed-task retries, and persistent semantic indexes.
- **Local workbench**: provides a desktop GUI and a local Web interface for non-command-line users.
- **Policy controls**: supports path allowlists, confidence thresholds, move restrictions, and local access tokens.
- **Local encrypted vault**: encrypts and decrypts files with password-derived keys.
- **Directory watching**: watches folders and automatically scans or plans newly added files after they become stable.
- **Extended formats**: supports documents, code files, archives, images, audio/video metadata, and optional video keyframe/audio analysis.

## Local Models

Default model configuration used by this project:

- Text model: `qwen2.5:7b`
- Vision model: `qwen2.5vl:3b`

Start Ollama:

```powershell
.\scripts\start_ollama.ps1
```

Pull models manually if needed:

```powershell
D:\local_ai\ollama\standalone\ollama.exe pull qwen2.5:7b
D:\local_ai\ollama\standalone\ollama.exe pull qwen2.5vl:3b
```

## Installation

Create or activate a Python environment, then install dependencies:

```powershell
pip install -r requirements.txt
```

If you use Conda, the project also includes:

```text
environment.yml
```

## Desktop GUI

For users unfamiliar with Python commands, double-click the root-level launcher:

```text
start_gui.bat
```

Or run it from PowerShell:

```powershell
.\scripts\start_gui.ps1
```

The desktop GUI supports:

- Selecting input, result, and classified-output directories
- Running environment diagnostics
- Scanning and classifying files
- Generating sort plans
- Applying sort plans, with staging as the default workflow
- Starting and opening the local Web workbench
- Opening result, classified-output, and project directories
- Viewing real-time logs

The GUI wraps the same OCR, vision model, classification, review, and organization logic used by the command-line interface.

## Local Web Workbench

Start the local Web workbench:

```powershell
python doc_manager\main.py serve --host 127.0.0.1 --port 8765
```

Open in your browser:

```text
http://127.0.0.1:8765
```

The workbench provides:

- File, review, risk, and cache summaries
- Recent jobs and recent files
- Category statistics
- Semantic search
- Audit report viewing
- Sort plan preview
- Review item editing
- Batch confirmation
- Watch event viewing
- Feedback preference statistics

By default, the server listens only on `127.0.0.1` and is not exposed to the LAN.

## Policies

Policy file:

```text
config/policies.json
```

Show current policies:

```powershell
python doc_manager\main.py policy show
```

Add allowed root directories:

```powershell
python doc_manager\main.py policy add-root --root "D:\Input Files"
python doc_manager\main.py policy add-root --root "D:\Organized Files"
```

Set policy values:

```powershell
python doc_manager\main.py policy set --key classification.min_confidence --value 0.8
python doc_manager\main.py policy set --key security.allow_move --value false
```

Run diagnostics:

```powershell
python doc_manager\main.py doctor
```

The workbench also includes a diagnostics page for Python dependencies, Ollama, OCR, ffprobe, database status, and allowed roots.

## Sensitive Context Review

Enable local-model review for sensitive information matches:

```powershell
python doc_manager\main.py policy set --key classification.sensitive_context_review --value true
python doc_manager\main.py policy set --key classification.sensitive_review_model --value qwen2.5:7b
```

The system first detects candidate risks such as ID numbers, phone numbers, bank cards, keys, medical records, salary information, and similar content with rules. Then it can ask a local text model whether the match is real sensitive information, test data, a code example, a public template, or a false positive. If the local model is unavailable, rule-based results are kept as the fallback.

## Local Encrypted Vault

Encrypt a file:

```powershell
python doc_manager\main.py vault encrypt "D:\file exchange\secret.pdf" --password "your-password"
```

Choose an output directory:

```powershell
python doc_manager\main.py vault encrypt "D:\file exchange\secret.pdf" --password "your-password" --output-dir "D:\file exchange\vault"
```

Encrypt and delete the original file:

```powershell
python doc_manager\main.py vault encrypt "D:\file exchange\secret.pdf" --password "your-password" --delete-original
```

Decrypt a vault file:

```powershell
python doc_manager\main.py vault decrypt "D:\file exchange\vault\secret.pdf.vault" --password "your-password" --output-dir "D:\file exchange\restored"
```

The vault uses `cryptography` Fernet encryption and derives keys from passwords with `PBKDF2HMAC-SHA256`. Encrypt and decrypt paths are checked against `allowed_roots` in `config/policies.json`.

## Scan and Classify

```powershell
python doc_manager\main.py scan "D:\Input Files" --output "D:\Classification Results"
```

By default, the project builds file profiles before classification. Images and scanned PDFs can use heavier OCR:

```powershell
python doc_manager\main.py scan "D:\Input Files" --output "D:\Classification Results" --ocr-engine auto
```

For repeated scans, enable incremental cache:

```powershell
python doc_manager\main.py scan "D:\Input Files" --output "D:\Classification Results" --ocr-engine auto --incremental
```

Specify models:

```powershell
python doc_manager\main.py scan "D:\Input Files" --llm-model qwen2.5:7b --vision-model qwen2.5vl:3b
```

## Directory Watching

Watch download, chat-file, or scanner-output directories:

```powershell
python doc_manager\main.py watch --root "D:\Downloads" --root "D:\WeChat Files" --output "D:\Classification Results" --classified-output "D:\Organized Files"
```

By default, new files are processed with `plan --incremental` after they become stable. To scan only:

```powershell
python doc_manager\main.py watch --root "D:\Downloads" --action scan --output "D:\Classification Results"
```

PowerShell launcher:

```powershell
.\scripts\start_watch.ps1 -Roots "D:\Downloads","D:\WeChat Files" -Output "D:\Classification Results" -ClassifiedOutput "D:\Organized Files"
```

Watch state is written to:

```text
watch_state.json
watch_events.jsonl
```

## OCR Engines

Available OCR engine modes:

- `auto`: tries PaddleOCR-VL, PP-StructureV3, then PP-OCRv5.
- `paddleocr_vl`: complex document visual-language parsing.
- `pp_structure_v3`: layout, table, formula, and seal-aware structured parsing.
- `pp_ocr_v5`: general high-accuracy OCR.
- `none`: skips OCR for quick tests.

## Video Understanding

```powershell
python doc_manager\main.py scan "D:\Input Files" --video-analysis keyframes
python doc_manager\main.py scan "D:\Input Files" --video-analysis full
```

Modes:

- `off` / `metadata`: uses file name, size, codec, duration, resolution, and other metadata only.
- `keyframes`: extracts representative frames with `ffmpeg` and sends them to the local vision model.
- `full`: adds optional local `faster-whisper` audio transcription on top of keyframe analysis.

Useful environment variables:

```powershell
$env:AI_SORTER_VIDEO_FRAMES="4"
$env:AI_SORTER_VIDEO_FRAME_INTERVAL="30"
$env:AI_SORTER_WHISPER_MODEL="base"
$env:AI_SORTER_WHISPER_LANGUAGE="zh"
$env:AI_SORTER_AUDIO_MAX_SECONDS="600"
```

If `ffmpeg` is not installed, the system falls back to metadata analysis. If `faster-whisper` is unavailable, `full` mode skips transcription while keeping keyframe recognition.

Persist default video policy:

```powershell
python doc_manager\main.py policy set --key video_analysis.mode --value keyframes
python doc_manager\main.py policy set --key video_analysis.frame_count --value 4
python doc_manager\main.py policy set --key video_analysis.audio_max_seconds --value 600
```

## Output Fields

Classification output includes:

- Content type
- Primary category
- Secondary category
- Tags
- Suggested path
- Confidence
- Classification reason
- Sensitive-risk level
- OCR status and OCR confidence

## File Profiling

Generate profiles and reports without classification:

```powershell
python doc_manager\main.py profile "D:\Input Files" --output "D:\Classification Results" --ocr-engine auto
```

Profile outputs:

- `file_profiles.jsonl`
- `profile_report.csv`
- `ocr_report.csv`
- `sensitive_report.csv`
- `duplicate_report.csv`
- `image_quality_report.csv`

Profiles include:

- Native text and OCR text
- OCR engine, status, confidence, and errors
- Image dimensions, brightness, blur, and quality issues
- SHA-256 and image perceptual fingerprints
- Sensitive risks such as ID numbers, phone numbers, bank cards, emails, keys, private keys, contracts, invoices, and medical records

## Supported Formats

Documents:

- `.txt`
- `.pdf`
- `.docx`
- `.xlsx`
- `.xlsm`
- `.csv`
- `.tsv`
- `.pptx`

Code:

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

Archives and media metadata:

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

Images:

- `.jpg`
- `.jpeg`
- `.png`
- `.webp`
- `.bmp`
- `.gif`
- `.tif`
- `.tiff`

## Semantic Search

```powershell
python doc_manager\main.py search "invoice amount" --limit 10
```

Images can also be found by semantic search because the project stores vision-model content type, category, tags, and reasoning in searchable chunks.

Filter examples:

```powershell
python doc_manager\main.py search "contract" --risk critical
python doc_manager\main.py search "invoice" --policy review --category Finance
python doc_manager\main.py search "low quality image" --quality low
python doc_manager\main.py search "course notes" --ext pdf --review
```

## Generate an Organization Plan

The recommended workflow is to generate a plan first, then copy or move files after review.

Generate a plan:

```powershell
python doc_manager\main.py plan "D:\Input Files" --output "D:\Classification Results" --classified-output "D:\Organized Files"
```

Generate an incremental plan:

```powershell
python doc_manager\main.py plan "D:\Input Files" --output "D:\Classification Results" --classified-output "D:\Organized Files" --incremental
```

Plan files:

- `D:\Classification Results\sort_plan.jsonl`
- `D:\Classification Results\sort_plan.csv`

Default rules:

- `confidence >= 0.70` and reliable model output: route to `primary category\secondary category`.
- `risk_level` is `high` or `critical`: route to `_security_quarantine`.
- Exact or near duplicates: route to `_duplicates`.
- Low-quality images: route to `_low_quality`.
- OCR failures that need rescanning: route to `_rescan_required`.
- Version-series files: route to `_version_archive`.
- Low-confidence or fallback results: route to `_review_required`.
- Duplicate target names receive a short hash suffix to avoid overwrites.

Sort plans include:

- `decision_id`
- `target_policy`
- `review_required`
- `relation_type`
- `relation_group_id`
- `duplicate_policy`
- `evidence`
- `conflicts`

Apply by copying:

```powershell
python doc_manager\main.py apply "D:\Classification Results\sort_plan.jsonl"
```

Apply by moving:

```powershell
python doc_manager\main.py apply "D:\Classification Results\sort_plan.jsonl" --move
```

Undo the previous apply operation:

```powershell
python doc_manager\main.py undo "D:\Classification Results\apply_report.jsonl"
```

Apply reports:

- `D:\Classification Results\apply_report.jsonl`
- `D:\Classification Results\apply_report.csv`

Undo reports:

- `D:\Classification Results\undo_report.jsonl`
- `D:\Classification Results\undo_report.csv`

## Human Review

Create a review queue from a sort plan:

```powershell
python doc_manager\main.py review "D:\Classification Results\sort_plan.jsonl"
```

Outputs:

- `review_plan.jsonl`
- `review_plan.csv`
- `review_summary.md`

Manually edit a decision:

```powershell
python doc_manager\main.py edit-decision "D:\Classification Results\sort_plan.jsonl" --source "note.txt" --category "Study" --subcategory "Machine Learning"
```

Save feedback:

```powershell
python doc_manager\main.py feedback --source "D:\Input Files\note.txt" --category "Study" --subcategory "Machine Learning"
```

Manage category aliases:

```powershell
python doc_manager\main.py categories alias --alias "Course" --category "Study" --subcategory "Course Materials"
python doc_manager\main.py categories list
```

Generate audit reports:

```powershell
python doc_manager\main.py audit --output "D:\Classification Results"
```

Audit outputs:

- `audit_report.md`
- `risk_audit.csv`
- `review_required.csv`
- `low_confidence.csv`

## Incremental Cache and Jobs

Show cache status:

```powershell
python doc_manager\main.py cache status
```

Clear cache:

```powershell
python doc_manager\main.py cache clear
```

List jobs:

```powershell
python doc_manager\main.py jobs list
```

Show failed jobs:

```powershell
python doc_manager\main.py jobs failed
```

Retry failed jobs:

```powershell
python doc_manager\main.py retry-failed --output "D:\Classification Results" --ocr-engine auto
```

Each `scan`, `plan`, and `retry-failed` run can generate:

- `run_report.md`
- `failed_tasks.csv`
- `cache_report.csv`

## Persistent Semantic Index

Build a FAISS index:

```powershell
python doc_manager\main.py index build
```

Show index status:

```powershell
python doc_manager\main.py index status
```

Search with the persistent index:

```powershell
python doc_manager\main.py search "contract" --use-index
```

## Private Deployment

Local-only workbench:

```powershell
.\scripts\start_workbench.ps1 -HostName 127.0.0.1 -Port 8765
```

Trusted LAN workbench:

```powershell
.\scripts\start_workbench.ps1 -HostName 0.0.0.0 -Port 8765
```

Local packaging:

```powershell
.\scripts\package_local.ps1
```

Background queue examples:

```powershell
python doc_manager\main.py queue add --job-action index-build --interval-minutes 1440 --priority 70 --max-attempts 3 --retry-delay-seconds 600
python doc_manager\main.py queue add --job-action retry-failed --interval-minutes 120 --priority 80 --max-attempts 5 --retry-delay-seconds 300
python doc_manager\main.py queue list
python doc_manager\main.py queue history
python doc_manager\main.py queue update --job-id JOB_ID --queue-action pause
python doc_manager\main.py queue update --job-id JOB_ID --queue-action resume
python doc_manager\main.py queue update --job-id JOB_ID --queue-action run-now
python doc_manager\main.py queue update --job-id JOB_ID --queue-action delete
.\scripts\start_scheduler.ps1
```

The workbench queue page supports priority, maximum attempts, retry delay, run now, pause/resume, deletion, and history.

The background scheduler writes `data\scheduler_lock.json` and `data\scheduler_heartbeat.json` to avoid duplicate queue execution by multiple schedulers. The workbench queue page displays recent heartbeat status.

## File Preview in the Workbench

- Plan and file pages provide a preview button.
- The plan page supports selecting multiple plans, confirming selected items, confirming all items, and dragging selected plans into target categories.
- Images and PDFs use native browser preview.
- Text, code, Office documents, spreadsheets, presentations, archives, audio, and video files use local extractors to generate excerpts or metadata summaries.
- Preview APIs are protected by `allowed_roots` and access-token checks.

## Preference Backup and Migration

```powershell
python doc_manager\main.py preferences export --path "D:\file exchange\classification_results\preferences_export.json"
python doc_manager\main.py preferences import --path "D:\file exchange\classification_results\preferences_export.json"
```

The exported JSON contains user corrections, category preference summaries, and extension preference summaries. It can be used when reinstalling, moving to another computer, or migrating to a NAS deployment.

The same export/import workflow is available in the workbench feedback preferences area.

## Windows Startup Tasks

```powershell
.\scripts\install_windows_tasks.ps1 -ProjectRoot "D:\file exchange"
```

## LAN Access Token

```powershell
python doc_manager\main.py policy set --key server.access_token --value "replace-with-a-long-random-token"
```

After a token is enabled, the workbench lets users enter and save it in the top-right corner. The browser stores the token locally and automatically attaches it to later API requests.

## Deployment References

- `deploy\README.md`
- `deploy\docker-compose.yml`
- `deploy\access-control.md`
- `deploy\nas\README.md`

## Repository Hygiene

The repository includes a `.gitignore` that excludes local databases, generated classification results, caches, logs, secrets, large local media samples, encrypted vault files, model artifacts, virtual environments, and build outputs.
