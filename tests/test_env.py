import os

from enableos import env


def test_env_file(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "old")
    monkeypatch.setenv("PATH_LIKE", "keep")
    file = tmp_path / ".env"
    file.write_text("# note\nOPENAI_API_KEY=\nPATH_LIKE=changed\n")
    assert env.load([tmp_path]) == file and os.environ["OPENAI_API_KEY"] == "old"       # blank: keep what Windows has
    file.write_text('OPENAI_API_KEY = "new"\r\n', encoding="utf-8-sig")
    env.load([tmp_path / "missing", tmp_path])
    assert os.environ["OPENAI_API_KEY"] == "new" and os.environ["PATH_LIKE"] == "keep"
