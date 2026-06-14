import sys
import time
from pathlib import Path

from desktop_gui import (
    DEFAULT_DB,
    GENERATED_OUTPUT_FILES,
    MAIN_SCRIPT,
    SYSTEM_OUTPUT_DIR_NAME,
    bool_setting,
    clean_log_text,
    latest_plan_file,
    load_gui_settings,
    next_available_port,
    powershell_script_command,
    python_command,
    redact_password_args,
    save_gui_settings,
    subprocess_env,
    system_output_dir,
)


def test_python_command_uses_current_interpreter_and_main_script():
    command = python_command("doctor")

    assert command[0] == sys.executable
    assert command[1] == str(MAIN_SCRIPT)
    assert "--db" in command
    assert str(DEFAULT_DB) in command
    assert command[-1] == "doctor"


def test_latest_plan_file_picks_newest_plan(tmp_path):
    older = tmp_path / "old" / "sort_plan.jsonl"
    newer = tmp_path / "new" / "sort_plan.jsonl"
    older.parent.mkdir()
    newer.parent.mkdir()
    older.write_text("{}", encoding="utf-8")
    time.sleep(0.02)
    newer.write_text("{}", encoding="utf-8")

    assert latest_plan_file(tmp_path) == newer


def test_latest_plan_file_returns_none_when_missing(tmp_path):
    assert latest_plan_file(tmp_path) is None


def test_powershell_script_command_uses_bypass_execution_policy(tmp_path):
    script = tmp_path / "start_ollama.ps1"
    command = powershell_script_command(script)

    assert command[:4] == ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass"]
    assert command[4] == "-Command"
    assert "OutputEncoding" in command[5]
    assert str(script) in command[5]


def test_gui_settings_round_trip(monkeypatch, tmp_path):
    settings_path = tmp_path / "gui_settings.json"
    monkeypatch.setattr("desktop_gui.GUI_SETTINGS_PATH", settings_path)

    save_gui_settings({"input_dir": "D:/demo", "diagnostic_reports": True})

    loaded = load_gui_settings()
    assert loaded["input_dir"] == "D:/demo"
    assert bool_setting(loaded, "diagnostic_reports", False) is True
    assert bool_setting({}, "diagnostic_reports", False) is False


def test_subprocess_env_passes_current_python():
    env = subprocess_env()

    assert env["PYTHONIOENCODING"] == "utf-8"
    assert env["PYTHONUTF8"] == "1"
    assert env["FILE_SORTER_PYTHON"] == sys.executable


def test_next_available_port_skips_used_port(monkeypatch):
    def fake_available(_host, port):
        return port == 8766

    monkeypatch.setattr("desktop_gui.is_port_available", fake_available)

    assert next_available_port("127.0.0.1", 8765, limit=3) == 8766


def test_system_output_dir_separates_when_same_as_classified(tmp_path):
    root = tmp_path / "review_result_package"

    assert system_output_dir(root, root) == root / SYSTEM_OUTPUT_DIR_NAME
    assert system_output_dir(root / "results", root / "classified") == root / "results"


def test_clean_log_text_removes_ansi_color_codes():
    assert clean_log_text("\x1b[32mUsing cached files.\x1b[0m") == "Using cached files."


def test_generated_output_file_set_contains_visible_outputs():
    assert "sort_plan.jsonl" in GENERATED_OUTPUT_FILES
    assert "classification_results.csv" in GENERATED_OUTPUT_FILES
    assert "apply_report.jsonl" in GENERATED_OUTPUT_FILES
    assert "docs.db" not in GENERATED_OUTPUT_FILES


def test_redact_password_args_hides_vault_password():
    command = python_command("vault", "encrypt", "secret.txt", "--password", "plain-password")

    redacted = redact_password_args(command)

    assert "plain-password" not in redacted
    assert "******" in redacted
