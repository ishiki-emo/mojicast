"""
Mojicast — 配信用リアルタイム字幕アプリ

起動方法:
    reazonspeech-env\\Scripts\\python.exe app.py

- コックピット窓（メイン）: エンジン制御・設定・字幕モニタ・プリセット
- 単語スタジオ窓（別窓）  : ホットワード登録 / エフェクト単語の管理
- OBS連携                : ブラウザソースに http://localhost:8765 を指定
"""
import os
import sys
import socket
import threading
import time

import apppaths  # noqa: F401  HF系より先に読み込み、凍結時のパス/オフライン設定を確定

import webview

import app_server
import platform_compat
import wordstore


UI_SESSION = int(time.time())  # WebView2が前回のUIを復元しないための起動単位キャッシュキー


def _fit(width, height, scale, work):
    """基準サイズへ倍率を掛け、画面の作業領域に収まる範囲へ抑える。

    拡大率を上げたとき、窓や最小サイズが画面より大きくなって
    タイトルバーやボタンに手が届かなくなるのを防ぐ。work が (0, 0)
    （取得できないOS・環境）のときはクランプせず倍率だけ掛ける。
    """
    max_w, max_h = work
    w = int(width * scale)
    h = int(height * scale)
    return (min(w, max_w) if max_w > 0 else w,
            min(h, max_h) if max_h > 0 else h)


def _screens():
    """全モニタの矩形 (x, y, 幅, 高さ) を論理pxで返す。取得できなければ空。"""
    try:
        return [(s.x, s.y, s.width, s.height) for s in webview.screens]
    except Exception:
        return []


def _on_screen(x, y, screens):
    """記憶した位置が、今のモニタ構成でつかめる場所にあるか。

    モニタを外した・配置を変えた後に画面外へ復元してしまうと、窓を
    動かすことも閉じることもできなくなる。左上がどれかのモニタ内に
    あり、かつタイトルバー相当（100x40）が残る場合だけ採用する。
    """
    for sx, sy, sw, sh in screens:
        if sx <= x <= sx + sw - 100 and sy <= y <= sy + sh - 40:
            return True
    return False


def _remembered(key, base_w, base_h, scale, work, cfg, screens, min_size=(900, 600)):
    """前回閉じたときの大きさ・位置を今の環境に合わせて返す → (幅, 高さ, x, y)

    記憶が無い・使えない場合は既定サイズと x=y=None（pywebviewが中央へ置く）。
    min_size は倍率を掛ける前の最小サイズ（設定画面の中身が入りきる大きさ）。
    """
    width, height = _fit(base_w, base_h, scale, work)
    geom = app_server.normalize_window_geometry(
        cfg.get("window_geometry") or {}).get(key)
    if not geom:
        return width, height, None, None

    # 記憶した大きさは「保存時の倍率での実サイズ」。倍率を変えていた場合は
    # 同じ比率で伸縮させ、中身が入りきらない大きさで開かないようにする。
    saved_scale = geom.get("scale") or scale
    ratio = scale / saved_scale if saved_scale > 0 else 1.0
    # 記憶値はその環境で実際に収まっていた大きさ。主モニタより広い別モニタへ
    # 置いていることもあるため、上限は全モニタ中の最大寸法で見る。
    limit = work
    if screens:
        limit = (max(s[2] for s in screens), max(s[3] for s in screens))
    width, height = _fit(geom["w"], geom["h"], ratio, limit)
    # 最小サイズを下回ると窓を作れない組み合わせが生じる
    min_w, min_h = _fit(min_size[0], min_size[1], scale, work)
    width, height = max(width, min_w), max(height, min_h)

    x, y = geom.get("x"), geom.get("y")
    if x is None or y is None or not _on_screen(x, y, screens):
        return width, height, None, None
    return width, height, x, y


class _WindowMemory:
    """窓の大きさ・位置を追い、閉じるときに次回起動用として残す。

    resized/moved は操作中に何度も飛ぶため、その都度 config へ書かず
    メモリ上の最新値だけ更新し、窓を閉じる時に一度だけ保存する。
    """

    def __init__(self, key, scale):
        self._key = key
        self._scale = scale   # 保存時の倍率。次回起動で倍率が変わった際の換算に使う
        self._geom = {}

    def attach(self, window, width, height, x, y):
        self._geom = {"w": int(width), "h": int(height)}
        if x is not None and y is not None:
            self._geom.update({"x": int(x), "y": int(y)})
        window.events.resized += self._on_resized
        window.events.moved += self._on_moved

    def _on_resized(self, width, height):
        self._geom["w"], self._geom["h"] = int(width), int(height)

    def _on_moved(self, x, y):
        # 最小化中のWindowsは -32000 のような座標を報告する（記憶しない）
        if x > -10000 and y > -10000:
            self._geom["x"], self._geom["y"] = int(x), int(y)

    def save(self):
        if not self._geom.get("w"):
            return
        try:
            app_server.save_window_geometry(
                self._key, dict(self._geom, scale=self._scale))
        except Exception:
            pass   # 記憶できなくても、次回は既定の大きさで開けばよい


class JsApi:
    """コックピットの JS から呼べるネイティブAPI"""

    def __init__(self, port, scale=1.0, work=(0, 0), screens=()):
        self._windows = {}   # key -> webview.Window
        self._memories = {}  # key -> _WindowMemory（閉じるときに大きさ・位置を残す）
        self._port = port    # 実際に起動しているポート（configの値ではなく起動時の実ポート）
        self._scale = scale  # GUI窓の拡大率（コックピットと揃える）
        self._work = work    # 画面の作業領域（拡大時のはみ出し防止）
        self._screens = screens   # 全モニタの矩形（記憶した位置が今も見えるかの判定用）
        self._closing = False

    def _open(self, key, title, path, width, height,
              background=None, scale=None, min_size=(900, 600)):
        if self._closing:
            return
        # configを読み直さず起動時の実ポートを使う。ポート変更は次回起動時反映で、
        # 変更後・再起動前は config != 実ポートとなり、別窓が接続先を誤るため（見切れず要修正）
        port = self._port
        scale = self._scale if scale is None else scale
        sep = "&" if "?" in path else "?"
        theme = app_server.load_config().get("theme", "light")
        if background is None:
            background = "#f7f9fc" if theme == "light" else "#0d1117"
        url = (f"http://127.0.0.1:{port}{path}{sep}s={self._scale}&v={UI_SESSION}"
               f"&theme={theme}")
        url = app_server.authenticated_ui_url(url)
        existing = self._windows.get(key)
        if existing is not None:
            # 同じ設定窓が開いていても、コックピットで押した入口へ切り替える。
            # 例: 「字幕」表示中にコックピットから「翻訳」の設定を押した場合。
            existing.load_url(url)
            # show() はWindows実装で Activate() も呼ぶ。最小化されている場合も
            # restore() してから前面へ戻し、内容だけ裏で変わる状態を防ぐ。
            existing.restore()
            existing.show()
            return
        win_w, win_h, win_x, win_y = _remembered(
            key, width, height, scale, self._work,
            app_server.load_config(), self._screens, min_size)
        w = webview.create_window(
            f"{title} — Mojicast",
            url,
            width=win_w, height=win_h, x=win_x, y=win_y,
            background_color=background, js_api=self)
        self._windows[key] = w
        memory = _WindowMemory(key, scale)
        memory.attach(w, win_w, win_h, win_x, win_y)
        self._memories[key] = memory
        w.events.closed += lambda: self._forget(key)

    def _forget(self, key):
        """窓が閉じられたときの後始末。大きさ・位置を次回起動用に残す。"""
        self._windows.pop(key, None)
        memory = self._memories.pop(key, None)
        if memory is not None:
            memory.save()

    def close_all_windows(self):
        """メイン窓の終了に合わせ、残っている補助窓をすべて閉じる"""
        self._closing = True
        windows = list(self._windows.values())
        # 破棄後のclosedイベントはアプリ終了に間に合わないことがあるため先に残す
        memories = list(self._memories.values())
        self._memories.clear()
        for memory in memories:
            memory.save()
        self._windows.clear()
        for window in windows:
            try:
                window.destroy()
            except Exception:
                # ほぼ同時に利用者が閉じた窓は、既に破棄済みの場合がある。
                pass

    def open_studio(self, query=""):
        """字幕の見た目と言葉を作るスタジオを別窓で開く

        query 例: "pillar=captions" / "pillar=translation" / "detail=words"
        """
        path = "/ui/studio" + (f"?{query}" if query else "")
        self._open("studio", "スタジオ", path, 1120, 840)

    def open_settings(self, query=""):
        """機器・AI・接続を扱うアプリ設定を別窓で開く"""
        path = "/ui/settings" + (f"?{query}" if query else "")
        self._open("settings", "アプリ設定", path, 980, 760)

    def open_lyric_lab(self):
        """リリック演出の比較デモを別窓で開く"""
        self._open("lyric_lab", "リリック演出ラボ", "/ui/lyric_lab", 1280, 800)

    def open_capture(self):
        """ウィンドウキャプチャ用の字幕窓（グリーンバック）を開く。

        TikTok LIVE Studio のリンクソースは配信ソフトの外から届く URL しか読めず、
        localhost の overlay を貼れない。そうした配信ソフトでは、この窓を
        ウィンドウキャプチャしてクロマキーで抜いてもらう。
        GUI の拡大率は掛けない（窓の大きさ＝取り込む映像の大きさ）。縦配信用に
        縦長へ変えても字幕が入るよう、最小サイズは小さく取る。
        WebView2 は窓が他の窓に隠れても描画を止めない（2026-12-02 実測）ので、
        配信ソフトの裏に回しても字幕は止まらない。最小化だけは取り込めない。
        """
        portrait = app_server.load_config().get("canvas") == "portrait"
        width, height = (405, 720) if portrait else (960, 540)
        self._open("capture", "字幕キャプチャ", "/ui/capture", width, height,
                   background="#00ff00", scale=1.0, min_size=(240, 240))
        # 前回は別の向きで閉じていた（記憶した大きさが今の向きと逆）なら縦横を入れ替える
        self.fit_capture()

    def fit_capture(self):
        """キャプチャ用の字幕窓の縦横を、配信画面の向き（config の canvas）に合わせる。
        コックピットで向きを切り替えたときにも呼ばれる。大きさは保ったまま入れ替えるだけ"""
        window = self._windows.get("capture")
        if window is None:
            return {"ok": True}
        portrait = app_server.load_config().get("canvas") == "portrait"
        w, h = window.width, window.height
        if w and h and (h > w) != portrait:
            window.resize(h, w)
        return {"ok": True}

    def close_window(self, key):
        """WebView内の window.close() では閉じられない補助窓をネイティブに閉じる"""
        if key not in ("studio", "settings", "lyric_lab"):
            return {"ok": False}
        window = self._windows.pop(key, None)
        if window is None:
            return {"ok": True}
        # この呼び出し自体が「閉じようとしている窓」のWebViewから来ている。
        # ここで同期destroyすると、pywebviewが戻り値を返すevaluate_jsが破棄済み
        # WebViewで宙に浮き、そのスレッド（非daemon）が永久待ちになって
        # アプリ終了をブロックする（macで顕在化・タイミング依存）。
        # 応答を返し終えてから破棄する。
        timer = threading.Timer(0.2, self._destroy_quietly, args=(window,))
        timer.daemon = True
        timer.start()
        return {"ok": True}

    @staticmethod
    def _destroy_quietly(window):
        try:
            window.destroy()
        except Exception:
            pass   # 利用者がほぼ同時に閉じた場合は破棄済み

    def open_external(self, url):
        """クレジット/連絡先などの外部URLをOSの既定ブラウザで開く。

        WebView2 内の <a target="_blank"> は外部ブラウザを開かないため、
        http/https に限定してネイティブに委譲する。
        """
        if not isinstance(url, str) or not url.startswith(("http://", "https://")):
            return {"ok": False}
        import webbrowser
        webbrowser.open(url, new=2)   # new=2: 可能なら新規ウィンドウ/タブ
        return {"ok": True}

    def pick_folder(self, start=""):
        """フォルダ選択ダイアログ（以前の Mojicast からの引き継ぎで旧フォルダを選ぶ）。

        選ばれたパス、キャンセルなら空文字を返す。
        """
        try:
            win = webview.windows[0]   # コックピット（親窓）に紐づける
            kw = {"directory": start} if isinstance(start, str) and os.path.isdir(start) else {}
            res = win.create_file_dialog(webview.FOLDER_DIALOG, **kw)
        except Exception:
            return {"ok": False, "path": ""}
        path = res[0] if isinstance(res, (list, tuple)) and res else (res or "")
        return {"ok": bool(path), "path": path}

    def open_collab(self):
        """後方互換: コラボ音声はアプリ設定へ集約"""
        self.open_settings("section=collab")

    def open_model(self):
        """後方互換: 認識モデルは聞き取り設定へ集約"""
        self.open_settings("section=hearing")

    # 後方互換: 旧エントリはすべて統合スタジオへ委譲
    def open_words(self):
        self.open_studio("tab=words")

    def open_style(self, query=""):
        self.open_studio(query)


def _port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        return s.connect_ex(("127.0.0.1", port)) != 0


def _can_bind(port: int) -> bool:
    """実際に開けるか。Windows が予約しているポート（WinError 10013）は
    接続チェックでは見分けられないので、bind して確かめる"""
    if not _port_free(port):
        return False
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def _suggest_port(avoid: int):
    """被らないポートの候補。既定 8765 に寄せた覚えやすい番号から探す"""
    for p in list(range(18765, 18800)) + list(range(28765, 28800)):
        if p != avoid and _can_bind(p):
            return p
    return None


def _is_mojicast(port: int) -> bool:
    """そのポートで待ち受けているのが Mojicast 自身か（二重起動の判定）"""
    import json
    import urllib.request
    try:
        with urllib.request.urlopen(
                f"http://127.0.0.1:{port}/api/style", timeout=2) as r:
            json.loads(r.read())
            return True
    except Exception:
        return False


def _fatal(msg: str):
    """起動不能エラーの通知。windowed exe ではコンソールが無いのでOSダイアログで出す"""
    if not platform_compat.fatal_dialog(msg):
        print(msg)
    sys.exit(1)


def _start_server(port: int) -> int:
    """サーバを起動して実際に使ったポートを返す。開けなければその場で
    別のポートを入力してもらう（起動できない状態ではコックピットを開けないため）"""
    while True:
        if not _port_free(port):
            if _is_mojicast(port):
                _fatal("Mojicast は既に起動しています。\n\n"
                       "タスクバーやタスクマネージャの Mojicast / msedgewebview2 を\n"
                       "確認してください。")
            reason = f"ポート {port} は別のアプリが使っています。"
        else:
            try:
                app_server.start(port)
                return port
            except OSError as e:
                # 待ち受け中のアプリは居ないのに開けないケース。Windows では
                # WSL/Docker/Hyper-V が winnat でポート範囲を予約していると
                # WinError 10013 になり、上の接続チェックはすり抜ける
                reason = (f"ポート {port} を開けません。\n"
                          "Windows やセキュリティソフトがこのポートを予約・ブロック"
                          "しています（WSL・Docker・Hyper-V を使っている PC でよく起きます）。\n"
                          f"（{e.__class__.__name__}: {e}）")
        port = _ask_port(reason, port)


def _ask_port(reason: str, failed: int) -> int:
    suggest = _suggest_port(failed)
    manual = (f"設定ファイル {wordstore.data_path('config.json')} の\n"
              f"\"port\": {failed} を別の番号に書き換えてから起動してください。\n"
              "（OBS のブラウザソースの URL のポート番号も同じ値に変更）")
    prompt = (reason + "\n\n別のポート番号で起動します。"
              + ("空いている番号を入れてあります。" if suggest else "") + "\n"
              "※ OBS のブラウザソースの URL のポート番号も、この番号に変更してください。")
    base = prompt
    while True:
        try:
            text = platform_compat.ask_text_dialog(prompt, str(suggest or ""))
        except platform_compat.DialogUnavailable:
            _fatal(reason + "\n\n" + manual)
        if text is None:   # キャンセル
            sys.exit(1)
        try:
            port = int(text)
        except ValueError:
            port = 0
        if 1024 <= port <= 65535:
            return port
        prompt = (f"「{text}」はポート番号として使えません。\n"
                  "1024〜65535 の数字を入力してください。\n\n" + base)


def main():
    cfg = app_server.load_config()
    port = cfg.get("port", 8765)
    if not (isinstance(port, int) and 1024 <= port <= 65535):
        port = 8765   # 設定が壊れていても起動は守る

    used = _start_server(port)
    if used != port:
        # 入力されたポートで起動できたので次回以降もそれを使う。
        # 下の cfg（窓の位置などの参照用）にも反映しておく
        with app_server._config_lock:
            saved = app_server.load_config()
            saved["port"] = used
            app_server.save_config(saved)
        cfg["port"] = used
        port = used

    # コックピット等のGUI窓のみ。overlay（OBSに映る字幕）には効かせない。
    # config の ui_scale が "auto" なら起動モニタからの自動判定。
    scale = app_server.resolve_ui_scale(cfg)
    work = platform_compat.screen_work_area()
    screens = _screens()

    api = JsApi(port, scale, work, screens)
    # 既定の高さは右カラム（トグル・単語セット・OBS・スタジオ入口）が
    # スクロールなしで収まる目安。最小構成のFullHD（scale 0.8）でも
    # 800*0.8=640px と画面高に収まる。拡大指定時は _fit が画面内へ抑える。
    # 前回この窓を閉じたときの大きさ・位置があればそちらを優先する。
    win_w, win_h, win_x, win_y = _remembered(
        "cockpit", 1100, 800, scale, work, cfg, screens)
    min_w, min_h = _fit(900, 600, scale, work)
    window = webview.create_window(
        "Mojicast",
        app_server.authenticated_ui_url(f"http://127.0.0.1:{port}/ui/cockpit?s={scale}&v={UI_SESSION}"
         f"&theme={cfg.get('theme', 'light')}"),
        width=win_w, height=win_h, x=win_x, y=win_y,
        min_size=(min_w, min_h),
        background_color="#0d1117" if cfg.get("theme") == "dark" else "#f7f9fc",
        js_api=api)
    memory = _WindowMemory("cockpit", scale)
    memory.attach(window, win_w, win_h, win_x, win_y)

    def on_closed():
        # コックピットをアプリの親窓として扱う。補助窓が残っていても閉じ、
        # 認識エンジンも止めて webview.start() を確実に終了させる。
        memory.save()
        api.close_all_windows()
        try:
            eng = app_server.get_engine()
            eng.stop()
        except Exception:
            pass

    window.events.closed += on_closed
    webview.start()  # 窓が全部閉じるまでブロック

    # 保険: pywebview内部の取り残しスレッド（非daemon）が interpreter shutdown を
    # 塞いでも、猶予後は確実にプロセスを終える。正常時はこの前に自然終了する。
    def _exit_watchdog():
        time.sleep(10)   # engine.stop(join≤5s) と応答返却の猶予
        os._exit(0)

    threading.Thread(target=_exit_watchdog, daemon=True).start()


if __name__ == "__main__":
    main()
