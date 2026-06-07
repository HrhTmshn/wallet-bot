# -*- mode: python ; coding: utf-8 -*-

from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

datas = [('icon.ico', '.')]
datas += collect_data_files('tzdata')
datas += collect_data_files('certifi')
datas += [(str(p), 'wallet/migrations') for p in Path('src/wallet/migrations').glob('*.sql')]

hiddenimports = [
    'pystray._win32',
    'PIL.Image',
]
hiddenimports += collect_submodules('groq')
hiddenimports += collect_submodules('google.genai')

a = Analysis(
    ['src/wallet/__main__.py'],
    pathex=['src'],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='wallet',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    icon='icon.ico',
    disable_windowed_traceback=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='wallet',
)
