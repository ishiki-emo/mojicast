"""OS依存処理の集約（Windows / macOS）

Windows専用API（winreg / GDI / windll / os.startfile / WASAPI）に触れてよいのは
このモジュールと proc_loopback.py だけ。他モジュールはここの関数を経由することで
OSを意識せず動く（tests/test_platform_isolation.py がこの約束を機械的に監視する）。

macOS側の実装は pywebview が依存する pyobjc（AppKit / Foundation）を利用する。
"""
import os
import subprocess
import sys

IS_WIN = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"


def collab_supported() -> bool:
    """1対1コラボが使えるOSか。

    実装が WASAPI プロセスループバック（proc_loopback.py・純Windows）のため
    Windows 限定。mac は将来 BlackHole 等の仮想デバイス経路で対応予定
    （ROADMAP 10章）。UI はこの値でコラボ欄をグレーアウトし、サーバ側も
    config への collab=True 書き込みを拒否する（多重ガード）。"""
    return IS_WIN


def vrchat_supported() -> bool:
    """VRChat 送信の UI を出す OS か。

    VRChat には macOS クライアントが無く、ローカルへの OSC 送信先が
    存在しないため Mac では欄ごと非表示にする（コラボと違い将来対応の
    予定も無いので、グレーアウトではなく出さない）。送信実装（vrcchat.py）
    自体は OS 非依存なので、config を手書きすれば動作は変わらない。"""
    return not IS_MAC


def ui_scale() -> float:
    """起動モニタの論理px幅からGUI窓の拡大率を自動で決める（overlayには効かせない）。

    論理pxの相場がOSで違うため分母は別々:
    - Windows: QHD(2560)以上=等倍、FullHDで約0.8、下限0.75
    - macOS: Retina論理幅は1280〜1728程度が相場なので1600を基準に緩く縮小

    ここが返すのは「自動」時の値のみ。利用者が config の ui_scale で明示した
    場合は app.py 側でこの値より優先される（等倍超の拡大も可能）。
    """
    try:
        if IS_WIN:
            import ctypes
            w = ctypes.windll.user32.GetSystemMetrics(0)   # SM_CXSCREEN（論理px）
            return max(0.75, min(1.0, round(w / 2400, 2)))
        if IS_MAC:
            from AppKit import NSScreen
            w = int(NSScreen.mainScreen().frame().size.width)
            return max(0.75, min(1.0, round(w / 1600, 2)))
    except Exception:
        pass
    return 1.0


def screen_work_area() -> tuple:
    """起動モニタの作業領域（タスクバー/Dockを除いた論理px）を (幅, 高さ) で返す。

    拡大率を上げたとき、窓や最小サイズが画面からはみ出して操作できなくなるのを
    防ぐためのクランプに使う。取得できないOS・環境では (0, 0) を返し、
    呼び元はクランプせずそのまま進む。
    """
    try:
        if IS_WIN:
            import ctypes
            from ctypes import wintypes

            class RECT(ctypes.Structure):
                _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG),
                            ("right", wintypes.LONG), ("bottom", wintypes.LONG)]

            rect = RECT()
            # SPI_GETWORKAREA=0x0030。プライマリモニタのタスクバーを除いた領域
            if ctypes.windll.user32.SystemParametersInfoW(
                    0x0030, 0, ctypes.byref(rect), 0):
                return rect.right - rect.left, rect.bottom - rect.top
        if IS_MAC:
            from AppKit import NSScreen
            # visibleFrame はメニューバー/Dockを除いた領域
            size = NSScreen.mainScreen().visibleFrame().size
            return int(size.width), int(size.height)
    except Exception:
        pass
    return 0, 0


def fatal_dialog(msg: str):
    """起動不能エラーの通知。windowed実行ではコンソールが無いのでOSのダイアログで出す。
    表示に失敗しても例外は投げない（呼び元が print へフォールバックできるよう False を返す）。"""
    try:
        if IS_WIN:
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, msg, "Mojicast", 0x10)  # MB_ICONERROR
            return True
        if IS_MAC:
            safe = msg.replace("\\", "\\\\").replace('"', '\\"')
            subprocess.run(
                ["osascript", "-e",
                 f'display alert "Mojicast" message "{safe}" as critical'],
                check=True, capture_output=True, timeout=60)
            return True
    except Exception:
        pass
    return False


class DialogUnavailable(Exception):
    """入力ダイアログを出せなかった（キャンセルとは区別する）"""


def ask_text_dialog(msg: str, default: str):
    """1行入力のダイアログ。入力値を返し、キャンセルなら None。
    出せなかったら DialogUnavailable（呼び元は手順の案内へフォールバックする）。
    tkinter は配布物から除外しているので、OS 標準の仕組みを外部プロセスで使う。"""
    try:
        if IS_WIN:
            # 文言は環境変数で渡し、PowerShell 側のクォート解釈を避ける
            env = dict(os.environ, MOJICAST_MSG=msg, MOJICAST_DEFAULT=default)
            # VB の InputBox は他の窓の裏に出ることがあるので、TopMost の
            # 小さなフォームを組む（起動直後は Mojicast の窓がまだ無い）
            script = r"""
Add-Type -AssemblyName System.Windows.Forms
[System.Windows.Forms.Application]::EnableVisualStyles()
$f = New-Object System.Windows.Forms.Form
$f.Text = 'Mojicast'; $f.TopMost = $true; $f.StartPosition = 'CenterScreen'
$f.FormBorderStyle = 'FixedDialog'; $f.MaximizeBox = $false; $f.MinimizeBox = $false
$f.AutoSize = $true; $f.AutoSizeMode = 'GrowAndShrink'
$f.Font = New-Object System.Drawing.Font('Yu Gothic UI', 10)
$p = New-Object System.Windows.Forms.FlowLayoutPanel
$p.FlowDirection = 'TopDown'; $p.AutoSize = $true; $p.Padding = 12
$l = New-Object System.Windows.Forms.Label
$l.Text = $env:MOJICAST_MSG; $l.AutoSize = $true
$l.MaximumSize = New-Object System.Drawing.Size(520, 0)
$t = New-Object System.Windows.Forms.TextBox
$t.Text = $env:MOJICAST_DEFAULT; $t.Width = 160
$t.Margin = New-Object System.Windows.Forms.Padding(3, 10, 3, 10)
$b = New-Object System.Windows.Forms.FlowLayoutPanel
$b.AutoSize = $true
$ok = New-Object System.Windows.Forms.Button
$ok.Text = 'このポートで起動'; $ok.AutoSize = $true; $ok.DialogResult = 'OK'
$ng = New-Object System.Windows.Forms.Button
$ng.Text = 'キャンセル'; $ng.AutoSize = $true; $ng.DialogResult = 'Cancel'
$b.Controls.AddRange(@($ok, $ng))
$p.Controls.AddRange(@($l, $t, $b))
$f.Controls.Add($p)
$f.AcceptButton = $ok; $f.CancelButton = $ng
$f.Add_Shown({ $f.Activate(); $t.Focus(); $t.SelectAll() })
if ($f.ShowDialog() -ne 'OK') { exit 2 }
[Console]::Out.Write($t.Text)
"""
            r = subprocess.run(
                ["powershell.exe", "-NoProfile", "-Command", script],
                env=env, capture_output=True, text=True, timeout=600,
                creationflags=0x08000000)   # CREATE_NO_WINDOW
            if r.returncode == 2:
                return None
            if r.returncode != 0:
                raise DialogUnavailable(r.stderr.strip())
            return r.stdout.strip()
        if IS_MAC:
            r = subprocess.run(
                ["osascript",
                 "-e", "on run argv",
                 "-e", 'text returned of (display dialog (item 1 of argv) '
                       'default answer (item 2 of argv) with title "Mojicast" '
                       'buttons {"キャンセル", "起動"} default button "起動" '
                       'cancel button "キャンセル")',
                 "-e", "end run", msg, default],
                capture_output=True, text=True, timeout=600)
            if r.returncode != 0:
                if "-128" in r.stderr:   # ユーザーがキャンセル
                    return None
                raise DialogUnavailable(r.stderr.strip())
            return r.stdout.strip()
    except DialogUnavailable:
        raise
    except Exception as e:
        raise DialogUnavailable(str(e)) from e
    raise DialogUnavailable("unsupported platform")


def os_ui_lang() -> str:
    """OSの表示言語 → 'ja'/'zh'/'en'/'ko'/'other'（初回のおすすめ設定用）"""
    try:
        if IS_WIN:
            import ctypes
            lid = ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0xFF
            return {0x11: "ja", 0x04: "zh", 0x09: "en", 0x12: "ko"}.get(lid, "other")
        if IS_MAC:
            from Foundation import NSLocale
            langs = NSLocale.preferredLanguages()
            head = str(langs[0])[:2] if langs else ""
            return head if head in ("ja", "zh", "en", "ko") else "other"
    except Exception:
        pass
    return "other"


def cpu_name() -> str:
    """CPUのモデル名（初回のおすすめ設定の適性判定用）。取得不能時は空文字。"""
    try:
        if IS_WIN:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                                r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as k:
                return winreg.QueryValueEx(k, "ProcessorNameString")[0].strip()
        if IS_MAC:
            out = subprocess.run(["sysctl", "-n", "machdep.cpu.brand_string"],
                                 capture_output=True, text=True, timeout=5)
            return out.stdout.strip()   # 例: "Apple M4"
    except Exception:
        pass
    return ""


def list_system_fonts() -> list:
    """インストール済みフォントのファミリー名一覧（キャッシュは呼び元が持つ）"""
    if IS_WIN:
        return _list_fonts_gdi()
    if IS_MAC:
        return _list_fonts_coretext()
    return []


def _list_fonts_gdi() -> list:
    """Windows GDI の EnumFontFamiliesExW で列挙"""
    import ctypes
    from ctypes import wintypes

    class LOGFONTW(ctypes.Structure):
        _fields_ = [
            ("lfHeight", wintypes.LONG), ("lfWidth", wintypes.LONG),
            ("lfEscapement", wintypes.LONG), ("lfOrientation", wintypes.LONG),
            ("lfWeight", wintypes.LONG), ("lfItalic", ctypes.c_byte),
            ("lfUnderline", ctypes.c_byte), ("lfStrikeOut", ctypes.c_byte),
            ("lfCharSet", ctypes.c_byte), ("lfOutPrecision", ctypes.c_byte),
            ("lfClipPrecision", ctypes.c_byte), ("lfQuality", ctypes.c_byte),
            ("lfPitchAndFamily", ctypes.c_byte),
            ("lfFaceName", ctypes.c_wchar * 32),
        ]

    gdi32 = ctypes.WinDLL("gdi32")
    user32 = ctypes.WinDLL("user32")
    names = set()
    PROC = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.POINTER(LOGFONTW),
                              ctypes.c_void_p, wintypes.DWORD, wintypes.LPARAM)

    def cb(lf, tm, ftype, lparam):
        name = lf.contents.lfFaceName
        if name and not name.startswith("@"):   # @付きは縦書き用
            names.add(name)
        return 1

    hdc = user32.GetDC(0)
    lf = LOGFONTW()
    lf.lfCharSet = 1  # DEFAULT_CHARSET: 全キャラセットを列挙
    gdi32.EnumFontFamiliesExW(hdc, ctypes.byref(lf), PROC(cb), 0, 0)
    user32.ReleaseDC(0, hdc)
    return sorted(names)


def _list_fonts_coretext() -> list:
    """macOS の NSFontManager でファミリー名を列挙"""
    from AppKit import NSFontManager
    fams = NSFontManager.sharedFontManager().availableFontFamilies()
    # 先頭 "." はシステム内部フォント（UI選択肢に出さない）
    return sorted(str(f) for f in fams if not str(f).startswith("."))


def open_folder(path: str):
    """OSのファイラでフォルダを開く。失敗時は OSError（呼び元の except OSError を維持）"""
    if IS_WIN:
        import os
        os.startfile(path)   # エクスプローラで開く
        return
    if IS_MAC:
        r = subprocess.run(["open", path], capture_output=True, text=True)
        if r.returncode != 0:
            raise OSError(r.stderr.strip() or f"open failed: {path}")
        return
    raise OSError(f"unsupported platform: {sys.platform}")
