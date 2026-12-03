"""最初から入っている名前の言語対応・サーバ側: 一覧の取得で訳し、保存では日本語に戻す。

data/ を一時フォルダへ向けて、実際の HTTP API を通す。
"""
import http.client
import json
import os
import tempfile
import threading
import unittest
from unittest import mock

import app_server
import wordstore

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _defaults(name, key):
    with open(os.path.join(ROOT, "defaults", name), encoding="utf-8") as f:
        return json.load(f)[key]


class BuiltinNamesServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._orig = (wordstore.DATA, wordstore.PROFILES_DIR, wordstore._ready)
        cls.tmp = tempfile.TemporaryDirectory()
        wordstore.DATA = cls.tmp.name
        wordstore.PROFILES_DIR = os.path.join(cls.tmp.name, "profiles")
        os.makedirs(wordstore.PROFILES_DIR)
        wordstore._ready = True
        cls.server = app_server._QuietHTTPServer(("127.0.0.1", 0), app_server.Handler)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        wordstore.DATA, wordstore.PROFILES_DIR, wordstore._ready = cls._orig
        cls.tmp.cleanup()

    def setUp(self):
        presets = _defaults("presets.json", "presets")
        presets.append(dict(presets[0], id="custom-1", name="漫画"))   # 複製（説明は同じ）
        app_server._write_json(app_server._presets_path(), {"presets": presets})
        app_server._write_json(app_server._boxes_path(),
                               {"boxes": _defaults("boxes.json", "boxes")})
        app_server._write_json(app_server._scenes_path(),
                               {"scenes": _defaults("scenes.json", "scenes")})
        self._lang("en")

    def _lang(self, lang):
        cfg = app_server.load_config()
        cfg["ui_lang"] = lang
        app_server.save_config(cfg)

    def _req(self, method, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request(method, path, json.dumps(body) if body is not None else None,
                     {"Authorization": "Bearer " + self.server.auth.ui_token,
                      "Content-Type": "application/json",
                      "Host": f"127.0.0.1:{self.port}"})
        res = conn.getresponse()
        data = json.loads(res.read())
        conn.close()
        return res.status, data

    def _names(self, path, key):
        status, data = self._req("GET", path)
        self.assertEqual(status, 200, data)
        return {x["id"]: x["name"] for x in data[key]}

    def test_lists_follow_ui_lang(self):
        self.assertEqual(self._names("/api/presets", "presets")["standard"], "Standard")
        self.assertEqual(self._names("/api/boxes", "boxes")["lower"], "Lower bar")
        self.assertEqual(self._names("/api/scenes", "scenes")["game"], "Gaming")
        self.assertEqual(self._names("/api/presets", "presets")["custom-1"], "漫画")
        self._lang("zh")
        self.assertEqual(self._names("/api/presets", "presets")["standard"], "标准")
        self._lang("ja")
        self.assertEqual(self._names("/api/presets", "presets")["standard"], "スタンダード")

    def test_style_defaults_follow_ui_lang(self):
        # 「初期状態に戻す」で差し込む既定データも同じ言語で
        self.assertEqual(self._names("/api/style-defaults", "presets")["cyber"], "Cyber")
        self.assertEqual(self._names("/api/style-defaults", "boxes")["top"], "Top bar")

    def test_save_keeps_japanese_on_disk(self):
        # 画面は訳した名前のまま一覧ごと送り返してくる。保存されるのは元の日本語
        for path, key, file in (("/api/presets", "presets", app_server._presets_path),
                                ("/api/boxes", "boxes", app_server._boxes_path),
                                ("/api/scenes", "scenes", app_server._scenes_path)):
            before = app_server._read_json(file(), {})
            _, shown = self._req("GET", path)
            with mock.patch.object(app_server, "broadcast"):
                status, data = self._req("POST", path, {key: shown[key]})
            self.assertEqual(status, 200, data)
            self.assertEqual(app_server._read_json(file(), {}), before, path)

    def test_deck_state_follows_ui_lang(self):
        st = app_server._deck_state()
        names = {k: {x["id"]: x["name"] for x in st[k]} for k in ("scenes", "presets", "boxes")}
        self.assertEqual(names["scenes"]["talk"], "Chatting")
        self.assertEqual(names["presets"]["telop"], "Variety Bold")
        self.assertEqual(names["boxes"]["bubble"], "Speech bubble")


if __name__ == "__main__":
    unittest.main()
