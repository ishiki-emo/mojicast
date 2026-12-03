"""Authentication boundaries over real HTTP, including the native-window bootstrap flow."""
import http.client
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import app_server
import local_auth
import wordstore

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None


class AuthFixture:
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.saved = (wordstore.DATA, wordstore.PROFILES_DIR, wordstore._ready)
        wordstore.DATA = cls.tmp.name
        wordstore.PROFILES_DIR = os.path.join(cls.tmp.name, "profiles")
        wordstore._ready = False
        wordstore.ensure_data()
        cls.server = app_server._QuietHTTPServer(("127.0.0.1", 0), app_server.Handler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(2)
        wordstore.DATA, wordstore.PROFILES_DIR, wordstore._ready = cls.saved
        cls.tmp.cleanup()

    def setUp(self):
        app_server.save_config(dict(app_server.DEFAULT_CONFIG))
        self.ui = self.server.auth.ui_token
        self.mcp = self.server.auth.rotate()

    def request(self, method, path, body=None, token=None, headers=None):
        h = dict(headers or {})
        if token is not None:
            h["Authorization"] = "Bearer " + token
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request(method, path, json.dumps(body) if body is not None else None, h)
            response = conn.getresponse()
            data = response.read()
            return response.status, data
        finally:
            conn.close()


class LocalAuthTests(AuthFixture, unittest.TestCase):
    def test_missing_invalid_and_query_credentials_cannot_change_or_read_config(self):
        for token in (None, "invalid"):
            for method, path, body in (("POST", "/api/config", {"mcp_allow_logs": True}),
                                       ("POST", "/api/start", {}),
                                       ("GET", "/api/config", None),
                                       ("GET", "/api/hotwords", None)):
                with self.subTest(method=method, path=path, supplied=token is not None):
                    self.assertEqual(self.request(method, path, body, token)[0], 401)
        self.assertEqual(self.request("POST", "/api/config?ui_session=" + self.ui,
                                     {"mcp_allow_logs": True})[0], 401)
        self.assertIs(app_server.load_config()["mcp_allow_logs"], False)

    def test_mcp_cannot_escalate_or_change_security_or_start_recording(self):
        for path, body in (("/api/config", {"mcp_allow_logs": True}),
                           ("/api/config", {"port": 12345}),
                           ("/api/config", {"preset": "standard", "save_log": False}),
                           ("/api/auth/mcp", {"action": "rotate"}),
                           ("/api/auth/mcp", {"action": "revoke"}),
                           ("/api/start", {}), ("/api/migrate", {}),
                           ("/api/words/export", {})):
            with self.subTest(path=path):
                self.assertEqual(self.request("POST", path, body, self.mcp)[0], 403)
        self.assertEqual(self.request("GET", "/api/auth/mcp", token=self.mcp)[0], 403)
        self.assertIs(app_server.load_config()["mcp_allow_logs"], False)
        self.assertTrue(self.server.auth.role(self.mcp) == "mcp")
        self.assertEqual(self.request("POST", "/api/config", {"preset": "standard"}, self.mcp)[0], 200)

    def test_logs_require_both_authentication_and_ui_permission(self):
        with patch.object(app_server, "recent_logs", return_value=[]) as read:
            self.assertEqual(self.request("GET", "/api/logs/recent")[0], 401)
            self.assertEqual(self.request("GET", "/api/logs/recent", token=self.mcp)[0], 403)
            read.assert_not_called()
            self.assertEqual(self.request("POST", "/api/config", {"mcp_allow_logs": True}, self.ui)[0], 200)
            self.assertEqual(self.request("GET", "/api/logs/recent", token=self.mcp)[0], 200)
            self.assertEqual(self.request("POST", "/api/config", {"mcp_allow_logs": False}, self.ui)[0], 200)
            self.assertEqual(self.request("GET", "/api/logs/recent", token=self.mcp)[0], 403)
            self.assertEqual(read.call_count, 1)

    def test_credential_rotation_revocation_and_restart(self):
        status, data = self.request("POST", "/api/auth/mcp", {"action": "rotate"}, self.ui)
        self.assertEqual(status, 200)
        fresh = json.loads(data)["token"]
        self.assertTrue(self.server.auth.role(self.mcp) is None)
        persisted = Path(self.server.auth.path).read_text(encoding="utf-8")
        self.assertFalse(fresh in persisted or self.ui in persisted)
        restarted = local_auth.LocalAuth(self.server.auth.path)
        self.assertTrue(restarted.role(fresh) == "mcp")
        self.assertTrue(restarted.role(self.ui) is None)
        self.assertEqual(self.request("POST", "/api/auth/mcp", {"action": "revoke"}, self.ui)[0], 200)
        self.assertTrue(self.server.auth.role(fresh) is None)
        self.assertFalse(local_auth.LocalAuth(self.server.auth.path).enabled())

    def test_deck_key_reaches_only_deck_endpoints(self):
        deck = self.server.auth.rotate(kind="deck")
        self.assertEqual(self.server.auth.role(deck), "deck")
        self.assertEqual(self.server.auth.role(self.mcp), "mcp")  # 別の鍵は残る
        for method, path, body in (("GET", "/api/config", None),
                                   ("GET", "/api/logs/recent", None),
                                   ("GET", "/events", None),
                                   ("POST", "/api/config", {"preset": "standard"}),
                                   ("POST", "/api/sample-caption", {"text": "x"}),
                                   ("POST", "/api/banned", {"words": []}),
                                   ("POST", "/api/engine", {"action": "start"}),
                                   ("POST", "/api/auth/deck", {"action": "rotate"}),
                                   ("GET", "/api/auth/deck", None)):
            with self.subTest(method=method, path=path):
                self.assertEqual(self.request(method, path, body, deck)[0], 403)
        # MCPの鍵では外部操作の窓口に届かない
        self.assertEqual(self.request("GET", "/api/deck/state", token=self.mcp)[0], 403)
        self.assertEqual(self.request("POST", "/api/deck/action", {"action": "clear"}, self.mcp)[0], 403)
        status, data = self.request("GET", "/api/deck/state", token=deck)
        self.assertEqual(status, 200)
        state = json.loads(data)
        self.assertEqual(state["engine"], "stopped")
        self.assertNotIn("mcp_allow_logs", state)
        status, data = self.request("POST", "/api/deck/action", {"action": "clear"}, deck)
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(data)["ok"])
        self.assertEqual(self.request("POST", "/api/deck/action", {"action": "nope"}, deck)[0], 400)

    def test_deck_actions_switch_settings(self):
        deck = self.server.auth.rotate(kind="deck")
        act = lambda body: self.request("POST", "/api/deck/action", body, deck)
        state = json.loads(self.request("GET", "/api/deck/state", token=deck)[1])
        target = next(p for p in state["presets"] if p["id"] != state["preset"])
        self.assertEqual(act({"action": "preset", "id": target["id"]})[0], 200)
        self.assertEqual(app_server.load_config()["preset"], target["id"])
        self.assertEqual(act({"action": "preset", "id": "no-such"})[0], 400)
        self.assertEqual(act({"action": "word_fx", "op": "toggle"})[0], 200)
        self.assertIs(app_server.load_config()["word_fx"], False)
        self.assertEqual(act({"action": "word_fx", "op": "on"})[0], 200)
        self.assertIs(app_server.load_config()["word_fx"], True)
        # 演出が未設定のグループは出せない／未知グループは拒否
        self.assertEqual(act({"action": "fx", "group": "笑い"})[0], 400)
        self.assertEqual(act({"action": "fx", "group": "<script>"})[0], 400)
        # 翻訳の切替は再起動を伴うので外部操作からは出さない
        self.assertEqual(act({"action": "translate", "op": "on"})[0], 400)
        self.assertEqual(act({"action": "translate_lang", "lang": "en"})[0], 400)
        self.assertIs(app_server.load_config()["translate"], False)

    def test_deck_word_profile_buttons(self):
        wordstore.create_profile("雑談")
        self.addCleanup(lambda: wordstore.delete_profile("雑談"))
        deck = self.server.auth.rotate(kind="deck")
        act = lambda body: self.request("POST", "/api/deck/action", body, deck)
        state = json.loads(self.request("GET", "/api/deck/state", token=deck)[1])
        # 名前だけ（中身の単語は出さない）。「共通のみ」は空文字の代わりに "*"
        self.assertEqual(state["word_profiles"][0], {"id": "*", "name": "共通のみ"})
        self.assertIn({"id": "雑談", "name": "雑談"}, state["word_profiles"])
        self.assertEqual(state["word_profile"], "*")
        status, data = act({"action": "word_profile", "id": "雑談"})
        self.assertEqual(status, 200)
        res = json.loads(data)
        self.assertEqual(app_server.load_config()["word_profile"], "雑談")
        self.assertEqual(res["state"]["word_profile"], "雑談")
        self.assertIn("「雑談」", res["message"])
        self.assertEqual(act({"action": "word_profile", "id": "*"})[0], 200)
        self.assertEqual(app_server.load_config()["word_profile"], "")
        # 存在しないセット・名前として不正な指定・指定なしは拒否し、設定は変えない
        for bad in ({"id": "no-such"}, {"id": "../x"}, {"id": 3}, {}):
            self.assertEqual(act({"action": "word_profile", **bad})[0], 400, bad)
        self.assertEqual(app_server.load_config()["word_profile"], "")

    def test_deck_counter_buttons(self):
        app_server._write_json(app_server._gambits_path(), {"cards": [
            {"id": "c1", "name": "やばい", "triggers": [{"type": "word", "words": ["やばい"]}]}]})
        app_server._gambit = None
        self.addCleanup(lambda: (app_server._write_json(app_server._gambits_path(), {"cards": []}),
                                 setattr(app_server, "_gambit", None)))
        deck = self.server.auth.rotate(kind="deck")
        act = lambda body: self.request("POST", "/api/deck/action", body, deck)
        state = json.loads(self.request("GET", "/api/deck/state", token=deck)[1])
        # 名前と数だけ（きっかけの語は外部へ出さない）
        self.assertEqual(state["counters"], [{"id": "c1", "name": "やばい", "value": 0, "enabled": True}])
        for op, want in (("add", 1), ("add", 2), ("sub", 1), ("reset", 0)):
            status, data = act({"action": "counter", "id": "c1", "op": op})
            self.assertEqual(status, 200)
            res = json.loads(data)
            self.assertEqual(res["state"]["counters"][0]["value"], want)
        self.assertIn("「やばい」を0にしました", res["message"])
        self.assertEqual(act({"action": "counter", "id": "no-such"})[0], 400)
        self.assertEqual(act({"action": "counter", "id": "c1", "op": "times"})[0], 400)

    def test_deck_and_mcp_keys_rotate_independently_and_persist(self):
        deck = self.server.auth.rotate(kind="deck")
        status, data = self.request("POST", "/api/auth/deck", {"action": "rotate"}, self.ui)
        self.assertEqual(status, 200)
        fresh = json.loads(data)["token"]
        self.assertIsNone(self.server.auth.role(deck))
        self.assertEqual(self.server.auth.role(self.mcp), "mcp")
        restarted = local_auth.LocalAuth(self.server.auth.path)
        self.assertEqual(restarted.role(fresh), "deck")
        self.assertEqual(restarted.role(self.mcp), "mcp")
        self.assertEqual(self.request("POST", "/api/auth/deck", {"action": "revoke"}, self.ui)[0], 200)
        self.assertIsNone(self.server.auth.role(fresh))
        self.assertFalse(local_auth.LocalAuth(self.server.auth.path).enabled("deck"))
        self.assertTrue(local_auth.LocalAuth(self.server.auth.path).enabled("mcp"))

    def test_migration_cannot_import_another_installations_credential(self):
        import migrate
        with tempfile.TemporaryDirectory() as old:
            data = Path(old)/"data"
            data.mkdir()
            (data/"config.json").write_text('{}', encoding="utf-8")
            foreign = local_auth.LocalAuth(str(data/"api_auth.json"))
            foreign_token = foreign.rotate()
            current = Path(self.tmp.name)/"migration-test"
            current.mkdir()
            local = local_auth.LocalAuth(str(current/"api_auth.json"))
            local_token = local.rotate()
            migrate.copy_data(old, str(current))
            migrated = local_auth.LocalAuth(str(current/"api_auth.json"))
            self.assertTrue(migrated.role(local_token) == "mcp")
            self.assertTrue(migrated.role(foreign_token) is None)

    def test_tokens_are_never_served_in_public_html_config_or_status(self):
        for path, token in (("/ui/settings", None), ("/ui/auth.js", None),
                            ("/api/auth/mcp", self.ui), ("/api/config", self.ui),
                            ("/api/config", self.mcp), ("/api/style", None)):
            status, data = self.request("GET", path, token=token)
            self.assertEqual(status, 200)
            self.assertFalse(self.ui.encode() in data or self.mcp.encode() in data)
        self.assertEqual(self.request("GET", "/ui/api_auth.json")[0], 404)

    def test_valid_credentials_do_not_bypass_origin_guard(self):
        self.assertEqual(self.request("POST", "/api/config", {"theme": "dark"}, self.ui,
                                     {"Origin": "https://attacker.invalid"})[0], 403)
        self.assertEqual(self.request("POST", "/api/config", {"theme": "dark"}, self.mcp,
                                     {"Sec-Fetch-Site": "cross-site"})[0], 403)

    def test_config_types_ranges_and_atomic_denial(self):
        original = app_server.load_config()
        for body in ([], {"unknown": True}, {"save_log": "false"}, {"interval": float("nan")},
                     {"max_utt": float("inf")}, {"silence_ms": -1}, {"port": 0},
                     {"device": []}, {"translate_langs": [1]}, {"min_speech_ms": 1},
                     {"theme": "dark", "mcp_allow_logs": 1}):
            with self.subTest(body=str(body)):
                self.assertEqual(self.request("POST", "/api/config", body, self.ui)[0], 400)
                self.assertEqual(app_server.load_config(), original)

    def test_mcp_cannot_remove_banned_words_or_change_mask(self):
        wordstore.save_banned(["秘密"])
        self.assertEqual(self.request("POST", "/api/banned", {"words": []}, self.mcp)[0], 403)
        self.assertEqual(self.request("POST", "/api/banned", {"words": ["秘密"], "mask_char": ""}, self.mcp)[0], 403)
        self.assertEqual(self.request("POST", "/api/banned", {"words": ["秘密", "追加"]}, self.mcp)[0], 200)
        self.assertEqual(wordstore.load_banned(), ["秘密", "追加"])

    def test_obs_still_connects_without_credentials_but_ui_sse_does_not(self):
        self.assertEqual(self.request("GET", "/")[0], 200)
        self.assertEqual(self.request("GET", "/api/style")[0], 200)
        self.assertEqual(self.request("GET", "/events")[0], 401)
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request("GET", "/events?overlay=1")
            response = conn.getresponse()
            self.assertEqual(response.status, 200)
            self.assertTrue(response.readline().startswith(b"data: "))
        finally:
            conn.close()


@unittest.skipIf(sync_playwright is None, "playwright unavailable")
class AuthBrowserTests(AuthFixture, unittest.TestCase):
    def test_bootstrap_reload_frames_and_token_controls_without_manual_headers(self):
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                for variant in ("new", "legacy"):
                    app_server.save_config({**app_server.DEFAULT_CONFIG, "ui_variant": variant})
                    page = browser.new_page()
                    try:
                        base = f"http://127.0.0.1:{self.port}"
                        page.goto(base + "/ui/settings?section=ai#mojicast_session=" + self.ui)
                        page.wait_for_function("() => document.getElementById('device').options.length > 0")
                        self.assertFalse(self.ui in page.url)
                        opened = page.evaluate("""() => new Promise(resolve => {
                            const es = new EventSource('/events');
                            es.onopen = () => { es.close(); resolve(true); };
                            es.onerror = () => { es.close(); resolve(false); };
                        })""")
                        self.assertTrue(opened)
                        page.click("#mcpIssue")
                        page.wait_for_function("() => document.getElementById('mcpToken').value.length > 30")
                        issued = page.input_value("#mcpToken")
                        self.assertTrue(self.server.auth.role(issued) == "mcp")
                        page.reload()
                        page.wait_for_function("() => document.getElementById('device').options.length > 0")
                        self.assertEqual(page.input_value("#mcpToken"), "")
                        page.click("#mcpRevoke")
                        page.wait_for_function("() => document.getElementById('mcpRevoke').disabled")
                        self.assertTrue(self.server.auth.role(issued) is None)
                        # Same-origin iframe inherits sessionStorage and authenticates itself.
                        page.evaluate("""() => {const f=document.createElement('iframe');f.id='authTestFrame';f.src='/ui/words';document.body.append(f)}""")
                        frame = page.frame_locator("#authTestFrame")
                        frame.locator("#fxTable").wait_for(state="attached")
                        response = page.frames[-1].evaluate("async () => (await fetch('/api/config')).status")
                        self.assertEqual(response, 200)
                        # Mac WKWebView wipes sessionStorage when another window closes,
                        # without reloading the page. The page must keep authenticating.
                        response = page.evaluate("async () => { sessionStorage.clear(); return (await fetch('/api/config')).status; }")
                        self.assertEqual(response, 200)
                        self.assertTrue(page.evaluate("() => !!sessionStorage.getItem('mojicast.ui.session')"))
                    finally:
                        page.close()
            finally:
                browser.close()


class TestUiTokenEnvTests(unittest.TestCase):
    """Release smoke tests pass a known UI secret through the environment."""

    def make(self, value):
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, {local_auth.TEST_UI_TOKEN_ENV: value}):
            auth = local_auth.LocalAuth(os.path.join(d, "api_auth.json"))
            leaked = local_auth.TEST_UI_TOKEN_ENV in os.environ
        return auth, leaked

    def test_valid_value_becomes_ui_token_and_is_removed_from_environment(self):
        token = "a" * 20 + "B-_9" * 4
        auth, leaked = self.make(token)
        self.assertEqual(auth.ui_token, token)
        self.assertEqual(auth.role(token), "ui")
        self.assertFalse(leaked)

    def test_short_or_unsafe_values_are_ignored(self):
        for value in ("", "short", "x" * 31, "x" * 40 + " ", "x" * 40 + "#y", "x" * 257):
            with self.subTest(value=value[:12]):
                auth, leaked = self.make(value)
                self.assertNotEqual(auth.ui_token, value)
                self.assertGreaterEqual(len(auth.ui_token), 32)
                self.assertFalse(leaked)
