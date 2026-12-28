# PyInstaller recipe shared by the macOS, Windows, and Linux build jobs.
import sys

from PyInstaller.utils.hooks import collect_all


datas = [("index.html", ".")]
binaries = []
hiddenimports = []
for package in (
    "TTS",
    "torch",
    "torchaudio",
    "torchcodec",
    "transformers",
    "webview",
    "pymupdf",
):
    package_datas, package_binaries, package_hiddenimports = collect_all(package)
    datas += package_datas
    binaries += package_binaries
    hiddenimports += package_hiddenimports

analysis = Analysis(
    ["desktop.py"],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)

python_archive = PYZ(analysis.pure)
executable = EXE(
    python_archive,
    analysis.scripts,
    [],
    exclude_binaries=True,
    name="TTSVoiceMaker",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
application_files = COLLECT(
    executable,
    analysis.binaries,
    analysis.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name="TTSVoiceMaker",
)

if sys.platform == "darwin":
    application = BUNDLE(
        application_files,
        name="TTSVoiceMaker.app",
        bundle_identifier="org.ttsvoicemaker.desktop",
        info_plist={
            "NSMicrophoneUsageDescription": (
                "TTS Voice Maker needs microphone access to record a voice sample "
                "for local narration."
            )
        },
    )
