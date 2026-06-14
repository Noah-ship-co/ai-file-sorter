"""多格式内容提取模块，尽量把文档、表格、压缩包、媒体和代码转成可分类文本。"""

import csv
import json
import re
import subprocess
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

from media_tools import find_media_tool

def extract_txt(path: Path) -> str:
    for encoding in ("utf-8", "utf-8-sig", "gbk", "gb18030"):
        try:
            return path.read_text(encoding=encoding, errors="ignore")
        except Exception:
            continue
    return ""


def extract_pdf(path: Path) -> str:
    try:
        import fitz
    except ImportError as exc:
        raise RuntimeError("缺少 PDF 解析依赖 PyMuPDF(fitz)，无法读取 PDF") from exc

    parts = []
    doc = fitz.open(path)
    try:
        for page in doc:
            text = page.get_text()
            if text:
                parts.append(text)
    finally:
        doc.close()
    return "\n".join(parts)


def extract_docx(path: Path) -> str:
    try:
        from docx import Document
    except ImportError as exc:
        raise RuntimeError("缺少 DOCX 解析依赖 python-docx，无法读取 DOCX") from exc

    doc = Document(path)
    parts = []
    for p in doc.paragraphs:
        text = p.text.strip()
        if text:
            parts.append(text)
    return "\n".join(parts)


def extract_spreadsheet(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in {".csv", ".tsv"}:
        delimiter = "\t" if ext == ".tsv" else ","
        return extract_delimited(path, delimiter)

    try:
        from openpyxl import load_workbook
    except ImportError as exc:
        raise RuntimeError("缺少 Excel 解析依赖 openpyxl，无法读取表格") from exc

    wb = load_workbook(path, read_only=True, data_only=True)
    formula_wb = load_workbook(path, read_only=True, data_only=False)
    parts = []
    try:
        for sheet_index, sheet in enumerate(wb.worksheets[:10]):
            parts.append(f"工作表：{sheet.title}")
            for row in sheet.iter_rows(max_row=200, values_only=True):
                values = [str(value).strip() for value in row if value is not None and str(value).strip()]
                if values:
                    parts.append(" | ".join(values))
            formulas = []
            formula_sheet = formula_wb.worksheets[sheet_index]
            for row in formula_sheet.iter_rows(max_row=200):
                for cell in row:
                    if isinstance(cell.value, str) and cell.value.startswith("="):
                        formulas.append(f"{cell.coordinate}:{cell.value}")
                    if len(formulas) >= 80:
                        break
                if len(formulas) >= 80:
                    break
            if formulas:
                parts.append("公式摘要：" + "；".join(formulas))
    finally:
        wb.close()
        formula_wb.close()
    return "\n".join(parts)


def extract_delimited(path: Path, delimiter: str) -> str:
    text = extract_txt(path)
    rows = []
    reader = csv.reader(text.splitlines(), delimiter=delimiter)
    for index, row in enumerate(reader):
        if index >= 300:
            break
        values = [cell.strip() for cell in row if cell.strip()]
        if values:
            rows.append(" | ".join(values))
    return "\n".join(rows)


def extract_pptx(path: Path) -> str:
    parts = []
    with zipfile.ZipFile(path) as zf:
        slide_names = sorted(name for name in zf.namelist() if name.startswith("ppt/slides/slide") and name.endswith(".xml"))
        chart_names = [name for name in zf.namelist() if name.startswith("ppt/charts/") and name.endswith(".xml")]
        media_names = [name for name in zf.namelist() if name.startswith("ppt/media/")]
        if chart_names:
            parts.append(f"图表数量：{len(chart_names)}")
        if media_names:
            parts.append(f"媒体资源数量：{len(media_names)}")
        for slide_index, name in enumerate(slide_names[:100], start=1):
            try:
                root = ET.fromstring(zf.read(name))
            except ET.ParseError:
                continue
            texts = []
            for node in root.iter():
                if node.tag.endswith("}t") and node.text and node.text.strip():
                    texts.append(node.text.strip())
            if texts:
                parts.append(f"幻灯片 {slide_index}: " + " ".join(texts))
    return "\n".join(parts)


def extract_archive_metadata(path: Path) -> str:
    if path.suffix.lower() != ".zip":
        return "\n".join([
            build_binary_metadata(path, "压缩包"),
            "深度解析状态：当前内置深度解析主要支持 zip；7z/rar 可作为后续接入 7-Zip 或 py7zr 的扩展点。",
        ])
    parts = [f"压缩包：{path.name}"]
    with zipfile.ZipFile(path) as zf:
        infos = zf.infolist()
        parts.append(f"文件数量：{len(infos)}")
        parts.extend(analyze_zip_project(zf, infos))
        ext_counts = {}
        for info in infos[:300]:
            marker = "/" if info.is_dir() else ""
            parts.append(f"{info.filename}{marker} | {info.file_size} bytes")
            suffix = Path(info.filename).suffix.lower() or "无扩展名"
            ext_counts[suffix] = ext_counts.get(suffix, 0) + 1
        if ext_counts:
            parts.append("扩展名统计：" + json.dumps(ext_counts, ensure_ascii=False))
        parts.extend(extract_zip_text_samples(zf, infos))
    return "\n".join(parts)


def extract_media_metadata(path: Path, media_type: str) -> str:
    base = build_binary_metadata(path, media_type)
    ffprobe = find_media_tool("ffprobe")
    if not ffprobe:
        return base
    try:
        completed = subprocess.run(
            [
                ffprobe,
                "-v", "quiet",
                "-print_format", "json",
                "-show_format",
                "-show_streams",
                str(path),
            ],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
    except Exception:
        return base
    if not completed.stdout.strip():
        return base
    try:
        data = json.loads(completed.stdout)
    except json.JSONDecodeError:
        return base
    return "\n".join([base, "媒体探测信息：", json.dumps(simplify_media_info(data), ensure_ascii=False, indent=2)])


def extract_code(path: Path) -> str:
    text = extract_txt(path)
    lines = text.splitlines()
    symbols = extract_code_symbols(text, path.suffix.lower())
    dependencies = extract_code_dependencies(text, path.suffix.lower())
    preview = "\n".join(lines[:500])
    return "\n".join([
        f"代码文件：{path.name}",
        f"扩展名：{path.suffix.lower()}",
        f"行数：{len(lines)}",
        f"符号：{'、'.join(symbols[:80])}",
        f"依赖：{'、'.join(dependencies[:80])}",
        "内容摘录：",
        preview,
    ]).strip()


def build_binary_metadata(path: Path, content_type: str) -> str:
    stat = path.stat()
    return "\n".join([
        f"文件类型：{content_type}",
        f"文件名：{path.name}",
        f"扩展名：{path.suffix.lower()}",
        f"文件大小：{stat.st_size} bytes",
        f"修改时间戳：{stat.st_mtime}",
    ])


def extract_zip_text_samples(zf: zipfile.ZipFile, infos: list[zipfile.ZipInfo]) -> list[str]:
    samples = []
    text_suffixes = {".txt", ".md", ".json", ".yaml", ".yml", ".csv", ".py", ".js", ".ts", ".html", ".css", ".sql"}
    for info in infos:
        if info.is_dir() or info.file_size > 256 * 1024:
            continue
        if Path(info.filename).suffix.lower() not in text_suffixes:
            continue
        try:
            raw = zf.read(info)
        except Exception:
            continue
        text = decode_bytes(raw)
        if text:
            samples.append(f"内部文件摘录：{info.filename}\n{text[:1200]}")
        if len(samples) >= 8:
            break
    return samples


def analyze_zip_project(zf: zipfile.ZipFile, infos: list[zipfile.ZipInfo]) -> list[str]:
    names = [info.filename for info in infos if not info.is_dir()]
    lower_names = {name.lower(): name for name in names}
    manifests = {
        "package.json": "Node/前端项目",
        "requirements.txt": "Python 项目",
        "pyproject.toml": "Python 项目",
        "setup.py": "Python 项目",
        "pom.xml": "Java Maven 项目",
        "build.gradle": "Java/Gradle 项目",
        "go.mod": "Go 项目",
        "cargo.toml": "Rust 项目",
        "composer.json": "PHP 项目",
        "gemfile": "Ruby 项目",
        "dockerfile": "容器化项目",
    }
    matched = []
    for lower_name, original in lower_names.items():
        base = Path(lower_name).name
        if base in manifests:
            matched.append((original, manifests[base]))
    language_counts = project_language_counts(names)
    parts = []
    if matched or language_counts:
        parts.append("项目画像：")
    if matched:
        project_types = sorted({kind for _name, kind in matched})
        parts.append("项目类型：" + "、".join(project_types[:8]))
        parts.append("关键清单：" + "、".join(name for name, _kind in matched[:12]))
    if language_counts:
        parts.append("主要语言：" + "、".join(f"{name}({count})" for name, count in language_counts[:8]))
    dependencies = extract_zip_dependencies(zf, matched)
    if dependencies:
        parts.append("依赖摘要：" + "、".join(dependencies[:80]))
    readme = first_readme_excerpt(zf, lower_names)
    if readme:
        parts.append("README 摘录：\n" + readme[:1600])
    return parts


def project_language_counts(names: list[str]) -> list[tuple[str, int]]:
    suffix_to_language = {
        ".py": "Python",
        ".js": "JavaScript",
        ".ts": "TypeScript",
        ".tsx": "TypeScript",
        ".jsx": "JavaScript",
        ".java": "Java",
        ".go": "Go",
        ".rs": "Rust",
        ".cpp": "C++",
        ".c": "C",
        ".cs": "C#",
        ".php": "PHP",
        ".rb": "Ruby",
        ".swift": "Swift",
        ".kt": "Kotlin",
        ".html": "HTML",
        ".css": "CSS",
        ".sql": "SQL",
    }
    counts = {}
    for name in names:
        language = suffix_to_language.get(Path(name).suffix.lower())
        if language:
            counts[language] = counts.get(language, 0) + 1
    return sorted(counts.items(), key=lambda item: item[1], reverse=True)


def extract_zip_dependencies(zf: zipfile.ZipFile, manifests: list[tuple[str, str]]) -> list[str]:
    dependencies = []
    for name, _kind in manifests[:12]:
        base = Path(name).name.lower()
        try:
            text = decode_bytes(zf.read(name))
        except Exception:
            continue
        if base == "package.json":
            dependencies.extend(parse_package_json_dependencies(text))
        elif base == "requirements.txt":
            dependencies.extend(parse_requirements_dependencies(text))
        elif base == "pyproject.toml":
            dependencies.extend(re.findall(r"^\s*([A-Za-z0-9_.-]+)\s*[<>=~!]", text, flags=re.M)[:40])
        elif base in {"go.mod", "cargo.toml", "composer.json", "pom.xml", "build.gradle"}:
            dependencies.extend(re.findall(r"[A-Za-z0-9_.:/@-]{3,}", text)[:40])
    return list(dict.fromkeys(dep for dep in dependencies if dep))


def parse_package_json_dependencies(text: str) -> list[str]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return []
    deps = []
    for key in ("dependencies", "devDependencies", "peerDependencies"):
        value = data.get(key) or {}
        if isinstance(value, dict):
            deps.extend(value.keys())
    return deps


def parse_requirements_dependencies(text: str) -> list[str]:
    deps = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or line.startswith("-"):
            continue
        deps.append(re.split(r"[<>=~!; ]+", line, maxsplit=1)[0])
    return deps


def first_readme_excerpt(zf: zipfile.ZipFile, lower_names: dict[str, str]) -> str:
    for lower_name, original in lower_names.items():
        if Path(lower_name).name.startswith("readme"):
            try:
                return decode_bytes(zf.read(original))
            except Exception:
                return ""
    return ""


def decode_bytes(data: bytes) -> str:
    for encoding in ("utf-8", "utf-8-sig", "gbk", "gb18030"):
        try:
            return data.decode(encoding, errors="ignore").strip()
        except Exception:
            continue
    return ""


def simplify_media_info(data: dict) -> dict:
    format_info = data.get("format") or {}
    streams = []
    for stream in data.get("streams") or []:
        streams.append({
            "codec_type": stream.get("codec_type"),
            "codec_name": stream.get("codec_name"),
            "duration": stream.get("duration"),
            "width": stream.get("width"),
            "height": stream.get("height"),
            "sample_rate": stream.get("sample_rate"),
            "channels": stream.get("channels"),
        })
    return {
        "duration": format_info.get("duration"),
        "bit_rate": format_info.get("bit_rate"),
        "format_name": format_info.get("format_name"),
        "tags": format_info.get("tags") or {},
        "streams": streams[:8],
    }


def extract_code_symbols(text: str, suffix: str) -> list[str]:
    patterns = [
        r"^\s*def\s+([A-Za-z_][\w]*)",
        r"^\s*class\s+([A-Za-z_][\w]*)",
        r"^\s*function\s+([A-Za-z_$][\w$]*)",
        r"^\s*const\s+([A-Za-z_$][\w$]*)\s*=",
        r"^\s*export\s+(?:class|function)\s+([A-Za-z_$][\w$]*)",
        r"^\s*(?:public|private|protected)?\s*(?:class|interface)\s+([A-Za-z_][\w]*)",
        r"^\s*func\s+([A-Za-z_][\w]*)",
        r"^\s*fn\s+([A-Za-z_][\w]*)",
    ]
    symbols = []
    for pattern in patterns:
        symbols.extend(re.findall(pattern, text, flags=re.M))
    if suffix in {".json", ".yaml", ".yml", ".toml"}:
        symbols.extend(re.findall(r"^\s*([A-Za-z_][\w.-]*)\s*[:=]", text, flags=re.M)[:80])
    return list(dict.fromkeys(symbols))


def extract_code_dependencies(text: str, suffix: str) -> list[str]:
    patterns = []
    if suffix == ".py":
        patterns = [
            r"^\s*import\s+([A-Za-z_][\w.]*)",
            r"^\s*from\s+([A-Za-z_][\w.]*)\s+import",
        ]
    elif suffix in {".js", ".ts", ".tsx", ".jsx"}:
        patterns = [
            r"from\s+['\"]([^'\"]+)['\"]",
            r"require\(['\"]([^'\"]+)['\"]\)",
            r"import\s+['\"]([^'\"]+)['\"]",
        ]
    elif suffix == ".java":
        patterns = [r"^\s*import\s+([A-Za-z_][\w.]*);"]
    elif suffix == ".go":
        patterns = [r"^\s*import\s+(?:\(|\"([^\"]+)\")", r"^\s*\"([^\"]+)\""]
    elif suffix == ".rs":
        patterns = [r"^\s*use\s+([A-Za-z_][\w:]*);"]
    dependencies = []
    for pattern in patterns:
        dependencies.extend(re.findall(pattern, text, flags=re.M))
    normalized = []
    for item in dependencies:
        if isinstance(item, tuple):
            item = next((part for part in item if part), "")
        if item:
            normalized.append(str(item).split(".")[0])
    return list(dict.fromkeys(normalized))


def extract_text(path: Path) -> str:
    ext = path.suffix.lower()
    if ext == ".txt":
        return extract_txt(path)
    if ext == ".pdf":
        return extract_pdf(path)
    if ext == ".docx":
        return extract_docx(path)
    if ext in {".xlsx", ".xlsm", ".csv", ".tsv"}:
        return extract_spreadsheet(path)
    if ext == ".pptx":
        return extract_pptx(path)
    if ext in {".zip", ".7z", ".rar"}:
        return extract_archive_metadata(path)
    if ext in {".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg"}:
        return extract_media_metadata(path, "音频")
    if ext in {".mp4", ".mov", ".mkv", ".avi", ".wmv", ".webm"}:
        return extract_media_metadata(path, "视频")
    if ext in {
        ".py", ".js", ".ts", ".tsx", ".jsx", ".java", ".go", ".rs",
        ".c", ".cpp", ".h", ".hpp", ".cs", ".php", ".rb", ".swift",
        ".kt", ".sql", ".html", ".css", ".scss", ".json", ".yaml",
        ".yml", ".toml", ".md", ".sh", ".ps1", ".bat",
    }:
        return extract_code(path)
    return ""
