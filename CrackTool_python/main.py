"""跑包工具入口；先处理冻结子进程，再创建 Qt 应用。"""
APP_VERSION = "0.1.0_beta"

if __name__ == "__main__":
    import multiprocessing
    multiprocessing.freeze_support()
    from modules.desktop_shell.crack_application import run
    raise SystemExit(run())
