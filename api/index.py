"""text2sql API 的主入口点。

对 ``dotenv`` / ``api.app_factory`` 的模块级导入做了保护，使得
``pip install queryweaver``（不带 ``[server]`` 额外依赖）仍然能够解析
``queryweaver`` 控制台脚本并显示友好的安装提示。
仅当服务端额外依赖存在时才暴露 ``app``，这样 uvicorn 的
``api.index:app`` 引用仍然可用。
"""

try:
    # 在任何于模块级读取 os.getenv 的应用导入之前加载 .env。
    from dotenv import load_dotenv
    load_dotenv()
    from api.app_factory import create_app  # pylint: disable=wrong-import-position

    app = create_app()
    _SERVER_AVAILABLE = True
    _SERVER_IMPORT_ERROR: Exception | None = None
except ImportError as _exc:
    # 仅 SDK 安装：服务端额外依赖不存在。把失败推迟到
    # ``main()``，这样导入 ``api.index``（例如通过控制台脚本
    # 入口点）在能够打印安装提示之前不会崩溃。
    app = None  # pylint: disable=invalid-name  # type: ignore[assignment]
    _SERVER_AVAILABLE = False
    _SERVER_IMPORT_ERROR = _exc


def main() -> None:
    """控制台脚本入口点（``pip install`` 之后的 ``queryweaver``）。

    需要 ``[server]`` 额外依赖（FastAPI + uvicorn）。仅执行
    ``pip install queryweaver`` 会安装 SDK；服务端可通过
    ``pip install queryweaver[server]`` 获得。
    """
    if not _SERVER_AVAILABLE:
        raise SystemExit(
            "queryweaver server requires the [server] extra. "
            "Install with: pip install queryweaver[server]\n"
            f"(missing: {_SERVER_IMPORT_ERROR})"
        )

    import os  # pylint: disable=import-outside-toplevel
    import uvicorn  # pylint: disable=import-outside-toplevel

    debug_mode = os.environ.get('FASTAPI_DEBUG', 'False').lower() == 'true'
    uvicorn.run(
        "api.index:app",
        host=os.environ.get("HOST", "127.0.0.1"),
        port=int(os.environ.get("PORT", "5000")),
        reload=debug_mode,
        log_level="info" if debug_mode else "warning",
    )


if __name__ == "__main__":
    main()
