"""数据目录备份/恢复（P3）。

只处理 `DATA_DIR`；不打包 `.env.local`（密钥不在数据目录里）。
恢复必须显式 `force=True` 才能写非空目录；解压时拒绝越界路径（zip slip）。
"""

from __future__ import annotations

import zipfile
from pathlib import Path


def create_backup(data_dir: Path | str, out_file: Path | str) -> dict[str, object]:
    """把 data_dir 打成 zip；输出：`{path, files, bytes}`。异常：目录不存在。"""
    source = Path(data_dir).resolve()
    if not source.is_dir():
        raise ValueError(f"DATA_DIR 不存在：{source}")
    target = Path(out_file)
    target.parent.mkdir(parents=True, exist_ok=True)
    files = 0
    total = 0
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for item in sorted(source.rglob("*")):
            if not item.is_file() or item.is_symlink():
                continue
            arcname = item.relative_to(source).as_posix()
            archive.write(item, arcname)
            files += 1
            total += item.stat().st_size
    return {"path": str(target), "files": files, "bytes": total}


def verify_backup(backup_file: Path | str) -> dict[str, object]:
    """校验 zip 可读；输出：`{path, files, bytes, ok}`。异常：不是合法 zip。"""
    path = Path(backup_file)
    with zipfile.ZipFile(path) as archive:
        bad = archive.testzip()
        infos = archive.infolist()
    return {
        "path": str(path),
        "files": len(infos),
        "bytes": sum(info.file_size for info in infos),
        "ok": bad is None,
    }


def restore_backup(
    backup_file: Path | str, data_dir: Path | str, *, force: bool = False
) -> dict[str, object]:
    """恢复 zip 到 data_dir；异常：目标非空且未 force、或包含越界路径。"""
    target = Path(data_dir).resolve()
    if target.exists() and any(target.iterdir()) and not force:
        raise ValueError("DATA_DIR 非空；恢复会覆盖，请显式 force=True")
    target.mkdir(parents=True, exist_ok=True)
    restored = 0
    with zipfile.ZipFile(backup_file) as archive:
        for info in archive.infolist():
            if info.is_dir():
                continue
            destination = (target / info.filename).resolve()
            if destination != target and target not in destination.parents:
                raise ValueError(f"备份包含越界路径：{info.filename}")
            destination.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info) as source, destination.open("wb") as output:
                output.write(source.read())
            restored += 1
    return {"path": str(target), "files": restored}
