"""Settings（Q1 D24：上限常量移出 Settings，只保留运行参数）。"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from app.contracts.runs import RunMode

APP_VERSION = "0.1.0"
CATALOG_VERSION = "catalog-v1"

_DATA_SUBDIRS = ("graphs", "packs", "runs", "blobs", "mocks", "traces", "backups")
# D181：索引库的文件名只有一个真相——`data_dir` 下的这个名字
DEFAULT_DB_NAME = "index.sqlite"


@dataclass(frozen=True)
class Settings:
    """运行期配置；平台上限见 `contracts.limits.PlatformLimits`。"""

    app_env: str = "local"
    api_host: str = "127.0.0.1"
    api_port: int = 8000
    data_dir: Path = field(default_factory=lambda: Path("./data"))
    # D181：索引库默认**派生自 data_dir**。之前的默认是 `./data/index.sqlite`（相对 cwd），
    # 于是"只给 data_dir 忘了 db_path"的构造会把图与运行写进进程的当前目录——
    # `backend/data` 被这样污染过两次（S15/S16），而那目录里的东西既不可复现也不该进版本库。
    # 显式传 `db_path`（或 env `DB_PATH`）仍然优先。
    db_path: Path = None  # type: ignore[assignment]

    snapshot_limit: int = 15
    snapshot_ttl_days: int = 7
    trace_ttl_days: int = 30
    pin_limit: int = 5

    default_mode: RunMode = "mock"
    # 公开部署的展示模式：游客可浏览，不能改图；是否允许运行由 demo_allow_run 决定。
    demo_mode: bool = False
    demo_allow_run: bool = False
    demo_max_runs_per_hour: int = 5
    demo_max_tokens: int = 4000
    demo_trusted_proxies: tuple[str, ...] = ("127.0.0.1", "::1")
    # Q1 D13：SSE 由前端直连后端 origin，所以跨域白名单必须能随部署走——
    # 站点托管在 Qoder Sites 时，前端与后端不同源，写死 localhost 会被浏览器拦掉。
    cors_origins: tuple[str, ...] = ("http://localhost:3000", "http://127.0.0.1:3000")
    llm_base_url: str = ""
    llm_model: str = ""
    llm_api_key: str = ""
    llm_timeout_s: int = 120
    # D171：代理是**显式配置**，不继承环境的 HTTP_PROXY（后者 URL 常带凭据，会顺着异常文本进 trace）
    llm_proxy: str = ""
    # D172：Settings 价表只是**兜底**，pack 的 model_profiles 带价时优先按包算；两者都没有 →
    # cost 预算禁用并留 warning（假价判超比"没价"更危险）
    llm_input_usd_per_1k: float | None = None
    llm_output_usd_per_1k: float | None = None

    app_version: str = APP_VERSION
    catalog_version: str = CATALOG_VERSION
    retention_interval_s: int = 3600
    # 文件/Shell/Git 节点的唯一可写根；默认 backend/workspace，Docker 里通常是 /workspace。
    workspace_dir: Path = field(default_factory=lambda: Path("./workspace"))

    def __post_init__(self) -> None:
        """没给 `db_path` 时派生成 `data_dir/index.sqlite`（D181；frozen 要绕 setattr）。"""
        if self.db_path is None:
            object.__setattr__(self, "db_path", Path(self.data_dir) / DEFAULT_DB_NAME)

    @property
    def runs_dir(self) -> Path:
        """运行目录根（Q1 §3.3）。"""
        return self.data_dir / "runs"

    @property
    def traces_dir(self) -> Path:
        """trace 目录，独立于 run（Q1 D20）。"""
        return self.data_dir / "traces"

    @property
    def graphs_dir(self) -> Path:
        """图定义目录根。"""
        return self.data_dir / "graphs"

    @property
    def packs_dir(self) -> Path:
        """能力包目录根。"""
        return self.data_dir / "packs"

    @property
    def blobs_dir(self) -> Path:
        """内容寻址对象目录根。"""
        return self.data_dir / "blobs"

    @property
    def mocks_dir(self) -> Path:
        """Mock 场景目录根。"""
        return self.data_dir / "mocks"

    @property
    def exports_dir(self) -> Path:
        """L1 定义包输出根；放在工作区里，前端文件面板可直接打开。"""
        return self.workspace_dir / "exports"

    @property
    def backups_dir(self) -> Path:
        """迁移备份目录（Q2 §3.4，保留最近 3 份）。"""
        return self.data_dir / "backups"

    @property
    def subdirs(self) -> tuple[str, ...]:
        """需要预创建的子目录名。"""
        return _DATA_SUBDIRS


def _int(raw: str | None, default: int) -> int:
    if raw is None or raw == "":
        return default
    return int(raw)


def _opt_float(raw: str | None) -> float | None:
    """价表用 None 表达"没配"，0 是**有值且为零**——两者不能混，否则 D172 的禁用逻辑就废了。"""
    if raw is None or raw.strip() == "":
        return None
    return float(raw)


ENV_LOCAL_NAME = ".env.local"


def env_local_path() -> Path:
    """输出：本地凭据文件路径；容器里用 ENV_FILE 指向持久化 data 卷。"""
    override = os.environ.get("ENV_FILE", "").strip()
    if override:
        return Path(override)
    return Path(__file__).resolve().parents[2] / ENV_LOCAL_NAME


def read_env_local(path: Path | None = None) -> dict[str, str]:
    """输出：`.env.local` 里的键值；异常：无——文件不在/读不了就当没有，不让启动依赖一个可选文件。

    只支持 `KEY=VALUE` 一行一条：`#` 开头是注释，值两侧的一对同名引号剥掉。
    不引第三方 dotenv：这是单用户本地沙箱的凭据投递口，语义就这么大。
    """
    target = path if path is not None else env_local_path()
    try:
        text = target.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return {}
    found: dict[str, str] = {}
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, _, value = stripped.partition("=")
        name = key.strip()
        raw = value.strip()
        if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in ("'", '"'):
            raw = raw[1:-1]
        if name:
            found[name] = raw
    return found


def write_env_local_values(values: Mapping[str, str]) -> Path:
    """把 LLM 配置写回 `.env.local`（保留其它键与注释）。

    仅用于本地单用户沙箱的“模型连接”面板；密钥不返回给前端、不进日志/导出包。
    采用临时文件 + `os.replace`，写完收紧权限（Windows 上权限语义有限）。
    """
    path = env_local_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    existing: list[str] = []
    if path.exists():
        try:
            existing = path.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError):
            existing = []
    pending = {str(key): str(value) for key, value in values.items()}
    out: list[str] = []
    for line in existing:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in line:
            out.append(line)
            continue
        key = line.partition("=")[0].strip()
        if key in pending:
            out.append(f"{key}={pending.pop(key)}")
        else:
            out.append(line)
    if out and out[-1].strip():
        out.append("")
    for key, value in pending.items():
        out.append(f"{key}={value}")
    text = "\n".join(out).rstrip("\n") + "\n"
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(text, encoding="utf-8")
    os.replace(temp, path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return path


def load_settings(env: Mapping[str, str] | None = None) -> Settings:
    """从环境变量构造 Settings；异常：`DEFAULT_MODE` 非 mock/real 时抛 ``ValueError``。

    D162：真实凭据走环境变量或本地 `.env.local`（gitignore），不建加密 secret 存储。
    `.env.local` 只填**环境里没有**的键——CI 与临时脚本用环境变量覆盖它才是可预期的方向。
    """
    source: Mapping[str, str] = os.environ if env is None else env
    if env is None:
        # 模型连接面板写入的文件优先于容器环境变量：否则 compose 里的空
        # LLM_API_KEY/默认 base/model 会在重启时把用户保存的配置顶掉。
        merged: dict[str, str] = dict(source)
        for key in ("LLM_BASE_URL", "LLM_MODEL", "LLM_API_KEY"):
            local = read_env_local().get(key)
            if local is not None:
                merged[key] = local
    else:
        merged = dict(source)

    def get(key: str) -> str | None:
        return merged.get(key)

    data_dir = Path(get("DATA_DIR") or "./data")
    db_path = Path(get("DB_PATH") or str(data_dir / DEFAULT_DB_NAME))
    default_mode = (get("DEFAULT_MODE") or "mock").strip().lower()
    if default_mode not in ("mock", "real"):
        raise ValueError(f"DEFAULT_MODE 只能是 mock/real，收到 {default_mode!r}")

    return Settings(
        app_env=get("APP_ENV") or "local",
        api_host=get("API_HOST") or "127.0.0.1",
        api_port=_int(get("API_PORT"), 8000),
        data_dir=data_dir,
        db_path=db_path,
        snapshot_limit=_int(get("SNAPSHOT_LIMIT"), 15),
        snapshot_ttl_days=_int(get("SNAPSHOT_TTL_DAYS"), 7),
        trace_ttl_days=_int(get("TRACE_TTL_DAYS"), 30),
        pin_limit=_int(get("PIN_LIMIT"), 5),
        default_mode=default_mode,  # type: ignore[arg-type]
        demo_mode=(get("DEMO_MODE") or "").strip().lower() in {"1", "true", "yes", "on"},
        demo_allow_run=(get("DEMO_ALLOW_RUN") or "").strip().lower() in {"1", "true", "yes", "on"},
        demo_max_runs_per_hour=_int(get("DEMO_MAX_RUNS_PER_HOUR"), 5),
        demo_max_tokens=_int(get("DEMO_MAX_TOKENS"), 4000),
        demo_trusted_proxies=tuple(
            item.strip()
            for item in (get("DEMO_TRUSTED_PROXIES") or "127.0.0.1,::1").split(",")
            if item.strip()
        ),
        cors_origins=tuple(
            dict.fromkeys(
                ["http://localhost:3000", "http://127.0.0.1:3000"]
                + [
                    item.strip()
                    for item in (get("API_CORS_ORIGINS") or "").split(",")
                    if item.strip()
                ]
            )
        ),
        workspace_dir=Path(get("WORKSPACE_DIR") or "./workspace"),
        llm_base_url=get("LLM_BASE_URL") or "",
        llm_model=get("LLM_MODEL") or "",
        llm_api_key=get("LLM_API_KEY") or "",
        llm_timeout_s=_int(get("LLM_TIMEOUT_S"), 120),
        llm_proxy=get("LLM_PROXY") or "",
        llm_input_usd_per_1k=_opt_float(get("LLM_INPUT_USD_PER_1K")),
        llm_output_usd_per_1k=_opt_float(get("LLM_OUTPUT_USD_PER_1K")),
        retention_interval_s=_int(get("RETENTION_INTERVAL_S"), 3600),
    )
