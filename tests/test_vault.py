from pathlib import Path

import vault
from vault import decrypt_file, encrypt_file


def allow_tmp_policy(tmp_path):
    return {
        "allowed_roots": [str(tmp_path)],
        "security": {"vault_root": str(tmp_path / "vault")},
    }


def test_vault_encrypts_and_decrypts_file(monkeypatch, tmp_path):
    monkeypatch.setattr(vault, "load_policy", lambda: allow_tmp_policy(tmp_path))
    source = tmp_path / "secret.txt"
    source.write_text("hello vault", encoding="utf-8")
    vault_dir = tmp_path / "vault"
    restore_dir = tmp_path / "restore"

    encrypted = encrypt_file(source, "pw", output_dir=vault_dir)
    decrypted = decrypt_file(encrypted.output_path, "pw", output_dir=restore_dir)

    assert Path(encrypted.output_path).suffix == ".vault"
    assert Path(decrypted.output_path).read_text(encoding="utf-8") == "hello vault"


def test_vault_encrypts_and_decrypts_directory(monkeypatch, tmp_path):
    monkeypatch.setattr(vault, "load_policy", lambda: allow_tmp_policy(tmp_path))
    source = tmp_path / "资料夹"
    nested = source / "子目录"
    nested.mkdir(parents=True)
    (source / "a.txt").write_text("root file", encoding="utf-8")
    (nested / "b.txt").write_text("nested file", encoding="utf-8")
    vault_dir = tmp_path / "vault"
    restore_dir = tmp_path / "restore"

    encrypted = encrypt_file(source, "pw", output_dir=vault_dir)
    decrypted = decrypt_file(encrypted.output_path, "pw", output_dir=restore_dir)
    restored = Path(decrypted.output_path)

    assert restored.name == "资料夹"
    assert (restored / "a.txt").read_text(encoding="utf-8") == "root file"
    assert (restored / "子目录" / "b.txt").read_text(encoding="utf-8") == "nested file"


def test_vault_delete_original_directory(monkeypatch, tmp_path):
    monkeypatch.setattr(vault, "load_policy", lambda: allow_tmp_policy(tmp_path))
    source = tmp_path / "to_encrypt"
    source.mkdir()
    (source / "a.txt").write_text("secret", encoding="utf-8")

    encrypted = encrypt_file(source, "pw", delete_original=True)

    assert Path(encrypted.output_path).exists()
    assert not source.exists()
