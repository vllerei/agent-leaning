"""workspace 工具：建目录不依赖占位文件。"""

from __future__ import annotations

import pytest

from app.parts.tools_registry import (
    check_project,
    create_dir,
    read_file,
    reset_run_workspace,
    set_run_workspace,
    write_file,
)


@pytest.mark.asyncio
async def test_create_dir_allows_empty_directories(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("WORKSPACE_DIR", str(tmp_path))

    for name in ("sub1", "sub2", "sub3"):
        result = await create_dir({"path": f"parent/{name}"})
        assert result["created"] is True
        assert result["empty"] is True
        assert (tmp_path / "parent" / name).is_dir()

    assert sorted(item.name for item in (tmp_path / "parent").iterdir()) == [
        "sub1",
        "sub2",
        "sub3",
    ]
    assert all(not any((tmp_path / "parent" / name).iterdir()) for name in ("sub1", "sub2", "sub3"))


@pytest.mark.asyncio
async def test_create_dir_rejects_escape_and_existing_file(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("WORKSPACE_DIR", str(tmp_path))
    with pytest.raises(ValueError, match="逃逸"):
        await create_dir({"path": "../escape"})

    (tmp_path / "file.txt").write_text("x", encoding="utf-8")
    with pytest.raises(ValueError, match="已是文件"):
        await create_dir({"path": "file.txt"})


@pytest.mark.asyncio
async def test_run_scope_writes_to_new_folder_and_reads_uploaded_files(
    monkeypatch, tmp_path
) -> None:
    monkeypatch.setenv("WORKSPACE_DIR", str(tmp_path))
    (tmp_path / "uploaded.txt").write_text("来自上传", encoding="utf-8")

    token = set_run_workspace(tmp_path / "runs" / "run_001")
    try:
        written = await write_file({"path": "project/main.py", "content": "print(1)"})
        assert written["path"] == "project/main.py"
        assert written["workspace_path"] == "runs/run_001/project/main.py"
        assert written["created"] is True
        assert (tmp_path / "runs" / "run_001" / "project" / "main.py").is_file()

        again = await write_file({"path": "project/main.py", "content": "print(2)"})
        assert again["created"] is False

        # 本次 run 写的文件优先；上传文件回退到全局 workspace。
        own = await read_file({"path": "project/main.py"})
        assert own["scope"] == "run"
        uploaded = await read_file({"path": "uploaded.txt"})
        assert uploaded["scope"] == "workspace"
        assert uploaded["workspace_path"] == "uploaded.txt"

        made = await create_dir({"path": "project/empty"})
        assert made["workspace_path"] == "runs/run_001/project/empty"
    finally:
        reset_run_workspace(token)

    assert not (tmp_path / "project").exists(), "写入不应漏到 workspace 根目录"


@pytest.mark.asyncio
async def test_write_file_rejects_empty_and_directory_paths(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("WORKSPACE_DIR", str(tmp_path))
    with pytest.raises(ValueError, match="需要 path"):
        await write_file({"content": "x"})
    with pytest.raises(ValueError, match="必须是文件"):
        await write_file({"path": ".", "content": "x"})


@pytest.mark.asyncio
async def test_python_write_reports_cross_file_import_mismatch(monkeypatch, tmp_path) -> None:
    """main.py 导入了 converter.py 没定义的函数时，write_file 立刻返回 static_check。"""
    monkeypatch.setenv("WORKSPACE_DIR", str(tmp_path))

    converter = await write_file(
        {
            "path": "md2html/converter.py",
            "content": "def convert(text):\n    return text\n",
        }
    )
    assert converter["static_check"]["ok"] is True

    main = await write_file(
        {
            "path": "md2html/main.py",
            "content": "from converter import markdown_to_html\n\nprint(markdown_to_html('x'))\n",
        }
    )
    check = main["static_check"]
    assert check["ok"] is False
    assert any(
        item["kind"] == "missing_name" and "markdown_to_html" in item["message"]
        for item in check["issues"]
    )

    fixed = await write_file(
        {
            "path": "md2html/main.py",
            "content": "from converter import convert\n\nprint(convert('x'))\n",
        }
    )
    assert fixed["static_check"]["ok"] is True


@pytest.mark.asyncio
async def test_check_project_finds_syntax_error_and_non_python_skips_check(
    monkeypatch, tmp_path
) -> None:
    monkeypatch.setenv("WORKSPACE_DIR", str(tmp_path))

    plain = await write_file({"path": "notes.txt", "content": "x"})
    assert "static_check" not in plain

    await write_file({"path": "pkg/broken.py", "content": "def nope(:\n"})
    result = await check_project({"path": "pkg"})
    assert result["ok"] is False
    assert result["issues"][0]["kind"] == "syntax"
    assert result["issues"][0]["line"] == 1
