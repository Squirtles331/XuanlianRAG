"""本机开发切片的专用启动入口。

目的：固定回环单进程运行；约束：不重载、不外发；边界：端口冲突直接失败。
"""

import uvicorn

from industrial_ai.bootstrap.app import create_app


def main() -> None:
    """以固定回环端口启动。

    目的：避免误用原对外监听入口；约束：由应用验证模式和凭据；边界：日志无访问头及路径。
    """
    app = create_app()
    if not hasattr(app.state, "kb_service"):
        raise RuntimeError("开发切片未显式开启")
    uvicorn.run(app, host="127.0.0.1", port=8000, workers=1, access_log=False, proxy_headers=False)


if __name__ == "__main__":
    main()
