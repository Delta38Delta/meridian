# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for the packaged Mac app.

Build with: pyinstaller desktop/meridian.spec --noconfirm
(or just run scripts/build_mac_app.sh). Produces dist/Meridian.app.

This is a separate, additive packaging target -- it has no effect on the
normal dev workflow (uvicorn api.main:app --reload, pytest).
"""

from pathlib import Path

from PyInstaller.utils.hooks import collect_all

project_root = Path(SPECPATH).resolve().parent

# scipy's compiled-extension layout (cython_blas, sparse.csgraph, etc.) isn't
# fully discoverable by PyInstaller's default static analysis.
scipy_datas, scipy_binaries, scipy_hiddenimports = collect_all("scipy")

a = Analysis(
    ["app.py"],
    pathex=[str(project_root)],
    binaries=scipy_binaries,
    datas=[
        (str(project_root / "frontend"), "frontend"),
        (str(project_root / "examples"), "examples"),
        *scipy_datas,
    ],
    hiddenimports=[
        # uvicorn picks these by string lookup, not static import, so
        # PyInstaller's analysis misses them without a hint.
        "uvicorn.logging",
        "uvicorn.loops.auto",
        "uvicorn.loops.asyncio",
        "uvicorn.protocols.http.auto",
        "uvicorn.protocols.http.h11_impl",
        "uvicorn.protocols.websockets.auto",
        "uvicorn.lifespan.on",
        "uvicorn.lifespan.off",
        *scipy_hiddenimports,
    ],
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
    name="Meridian",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,  # windowed app -- no Terminal window on launch
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="Meridian",
)

# Bump this version (both occurrences below) together with
# frontend/app.js's MERIDIAN_VERSION constant and frontend/index.html's
# <title> -- there's no templating/build step tying these together, so
# they only stay in sync if every release bumps all three by hand.
app = BUNDLE(
    coll,
    name="Meridian.app",
    icon=str(project_root / "desktop" / "assets" / "Meridian.icns"),
    bundle_identifier="com.meridian.app",
    version="1.7.6.1",
    info_plist={
        "CFBundleName": "Meridian",
        "CFBundleDisplayName": "Meridian",
        "CFBundleShortVersionString": "1.7.6.1",
        "NSHighResolutionCapable": True,
        "LSMinimumSystemVersion": "11.0",
    },
)
