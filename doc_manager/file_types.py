"""文件类型清单模块，集中维护项目目前支持处理的扩展名。"""

DOCUMENT_EXTS = {".txt", ".pdf", ".docx"}
SPREADSHEET_EXTS = {".xlsx", ".xlsm", ".csv", ".tsv"}
PRESENTATION_EXTS = {".pptx"}
ARCHIVE_EXTS = {".zip", ".7z", ".rar"}
AUDIO_EXTS = {".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg"}
VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".avi", ".wmv", ".webm"}
CODE_EXTS = {
    ".py", ".js", ".ts", ".tsx", ".jsx", ".java", ".go", ".rs",
    ".c", ".cpp", ".h", ".hpp", ".cs", ".php", ".rb", ".swift",
    ".kt", ".sql", ".html", ".css", ".scss", ".json", ".yaml",
    ".yml", ".toml", ".md", ".sh", ".ps1", ".bat",
}
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif", ".tif", ".tiff"}

TEXT_LIKE_EXTS = DOCUMENT_EXTS | SPREADSHEET_EXTS | PRESENTATION_EXTS | ARCHIVE_EXTS | AUDIO_EXTS | VIDEO_EXTS | CODE_EXTS
SUPPORTED_EXTS = TEXT_LIKE_EXTS | IMAGE_EXTS
