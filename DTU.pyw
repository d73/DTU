"""Windowless Windows bootstrap for the DTU WebView2 workspace."""
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parent
PROJECT = ROOT / "launcher"
OUTPUT = PROJECT / "bin" / "Release"
TARGETS = [OUTPUT / ("net8.0-windows" + suffix) for suffix in ("", "-alternate")]


def current(folder):
    dll = folder / "DTU.dll"
    if not (folder / "DTU.exe").is_file() or not dll.is_file():
        return False
    built = dll.stat().st_mtime_ns
    return all(p.stat().st_mtime_ns <= built for p in PROJECT.iterdir()
               if p.suffix.lower() in {".cs", ".csproj", ".ico", ".manifest"})


def build():
    # Only cold builds need feedback before the native launcher can paint.
    import tkinter as tk
    from tkinter import ttk

    window = tk.Tk()
    window.title("DTU")
    window.resizable(False, False)
    window.protocol("WM_DELETE_WINDOW", lambda: None)
    ttk.Label(window, text="Preparing Team Builder…", padding=20).pack()
    progress = ttk.Progressbar(window, mode="indeterminate", length=320)
    progress.pack(padx=20, pady=(0, 20))
    progress.start()
    try:
        window.update()
        for folder in TARGETS:
            process = subprocess.Popen(
                ["dotnet", "build", PROJECT / "DTU.csproj", "-c", "Release",
                 "--nologo", "-p:CopyRetryCount=0", "-o", folder],
                cwd=ROOT, creationflags=subprocess.CREATE_NO_WINDOW,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            while process.poll() is None:
                window.after(75)
                window.update()
            if process.returncode == 0:
                return folder
        raise RuntimeError(r"Build failed. Run dotnet build launcher\DTU.csproj -c Release for details.")
    finally:
        window.destroy()


def launch():
    config = ROOT / "TermGrid" / "config"
    if not config.is_dir():
        raise FileNotFoundError(f"Missing configuration folder: {config}")
    folder = next((path for path in TARGETS if current(path)), None) or build()
    subprocess.Popen([folder / "DTU.exe", "--import-profiles"], cwd=config,
                     creationflags=subprocess.CREATE_NO_WINDOW)


if __name__ == "__main__":
    try:
        launch()
    except Exception as error:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, str(error), "DTU startup", 16)
