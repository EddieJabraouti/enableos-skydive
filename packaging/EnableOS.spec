# Build with: uv run pyinstaller packaging/EnableOS.spec --noconfirm
from PyInstaller.utils.hooks import collect_all, collect_submodules

datas, binaries, hidden = [], [], collect_submodules("winrt") + ["comtypes.stream", "comtypes.gen"]
for package in ("sherpa_onnx", "winrt", "comtypes"):
    d, b, h = collect_all(package)
    datas += d
    binaries += b
    hidden += h
a = Analysis(["launch.py"], pathex=[".."], datas=datas, binaries=binaries, hiddenimports=hidden,
             excludes=["tkinter", "pytest", "PySide6.QtNetwork", "PySide6.QtQml", "PySide6.QtQuick"])
exe = EXE(PYZ(a.pure), a.scripts, exclude_binaries=True, name="EnableOS", icon="EnableOS.ico", console=False)
COLLECT(exe, a.binaries, a.datas, name="EnableOS")
