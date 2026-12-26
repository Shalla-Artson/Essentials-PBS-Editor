# Build on Windows with:  pyinstaller --noconfirm PBSEditor.spec
a = Analysis(["main.py"], excludes=["tkinter", "pytest"])
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, a.binaries, a.datas, name="PBSEditor", console=False, upx=False)
