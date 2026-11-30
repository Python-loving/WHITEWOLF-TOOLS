# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_dynamic_libs
from PyInstaller.utils.hooks import collect_all

datas = [('C:\\Users\\sionukk\\Desktop\\WHITEWOLF-TOOLS\\scanner.py', '.'), ('C:\\Users\\sionukk\\Desktop\\WHITEWOLF-TOOLS\\config.json', '.')]
binaries = []
hiddenimports = ['requests', 'pynput.keyboard', 'mss', 'sqlite3', 'webbrowser', 'cv2', 'colorama', 'asyncio', 're', 'subprocess', 'pathlib', 'uuid', 'telegram', 'telegram.ext', 'telegram.ext._application', 'telegram.ext._handlers', 'telegram.ext._handlers.commandhandler', 'telegram.ext._handlers.messagehandler', 'telegram.ext.filters']
binaries += collect_dynamic_libs('sqlite3')
tmp_ret = collect_all('telegram')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]


a = Analysis(
    ['..\\obf\\covid.py'],
    pathex=['.'],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='Tools',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['C:\\Users\\sionukk\\Downloads\\Icon.ico'],
)
