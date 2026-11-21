import threading
import numpy as np
import time
import unittest
import queue

from engine import (
    AUDIO_QUEUE_MAX_BLOCKS,
    AUDIO_QUEUE_RECOVER_BLOCKS,
    SAMPLE_RATE,
    TRANSLATE_FAIL_WARN,
    TRANSLATION_QUEUE_MAX_ITEMS,
    TRANSLATION_QUEUE_RECOVER_ITEMS,
    WINDOW_SIZE,
    CaptionEngine,
    _offer_bounded_latest,
    _aux_precision,
    _should_emit_partial,
    _translate_signature,
    extra_translate_langs,
    translate_targets,
)


def wait_until(predicate, timeout=2.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


class ControlledEngine(CaptionEngine):
    """モデル・音声デバイスを使わずライフサイクルだけを試すエンジン。"""

    def __init__(self, *, block_load=False, fail_load_times=0,
                 stream_error=None, stream_exits=False, block_notice=False):
        self.events = []
        self._events_lock = threading.Lock()
        super().__init__(on_state=self._record_state)
        self.block_load = block_load
        self.fail_load_times = fail_load_times
        self.initial_stream_error = stream_error
        self.stream_exits = stream_exits
        self.block_notice = block_notice
        self.notice_entered = threading.Event()
        self.release_notice = threading.Event()
        self.load_entered = threading.Event()
        self.release_load = threading.Event()
        self.stream_started = threading.Event()
        self.load_calls = 0
        self.stream_calls = 0

    def _record_state(self, state, detail=""):
        with self._events_lock:
            self.events.append((state, detail))
        if self.block_notice and state == "loading":
            self.notice_entered.set()
            self.release_notice.wait(2)

    def _load(self, _cfg):
        self.load_calls += 1
        self.load_entered.set()
        if self.block_load:
            self.release_load.wait(2)
        if self.fail_load_times:
            self.fail_load_times -= 1
            raise RuntimeError("test load failure")

    def _open_log(self, _cfg):
        self._logf = None

    def _build_masker(self, _cfg):
        return None

    def _build_glossary(self, _cfg):
        return None

    def _hotword_entries(self, _cfg):
        return []

    def _resolve_sources(self, _cfg):
        return [(None, "", True)]

    def _stream_loop(self, _cfg, _device, _speaker, _primary):
        self.stream_calls += 1
        self.stream_started.set()
        if self.initial_stream_error:
            self._stream_error = self.initial_stream_error
            self._stop.set()
            return
        if self.stream_exits:
            return
        self._stop.wait(2)


class CaptionEngineLifecycleTests(unittest.TestCase):
    def tearDown(self):
        engine = getattr(self, "engine", None)
        if engine is not None:
            if hasattr(engine, "release_notice"):
                engine.release_notice.set()
            if hasattr(engine, "release_load"):
                engine.release_load.set()
            engine.stop(timeout=1)

    def test_concurrent_start_requests_create_only_one_session(self):
        self.engine = ControlledEngine(block_load=True)
        callers = 16
        barrier = threading.Barrier(callers)
        results = []
        result_lock = threading.Lock()

        def request_start():
            barrier.wait()
            accepted = self.engine.start({"request": "same"})
            with result_lock:
                results.append(accepted)

        threads = [threading.Thread(target=request_start) for _ in range(callers)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=1)

        self.assertTrue(self.engine.load_entered.wait(1))
        self.assertEqual(results.count(True), 1)
        self.assertEqual(results.count(False), callers - 1)
        self.assertEqual(self.engine.load_calls, 1)
        self.assertEqual(self.engine.lifecycle_state, "starting")

    def test_stop_during_load_blocks_restart_and_never_opens_audio(self):
        self.engine = ControlledEngine(block_load=True)
        self.assertTrue(self.engine.start({}))
        self.assertTrue(self.engine.load_entered.wait(1))

        self.assertFalse(self.engine.stop(timeout=0.01))
        self.assertEqual(self.engine.lifecycle_state, "stopping")
        self.assertFalse(self.engine.start({}))
        self.assertEqual(self.engine.load_calls, 1)

        self.engine.release_load.set()
        self.assertTrue(wait_until(
            lambda: self.engine.lifecycle_state == "stopped"
            and self.engine._thread is None
        ))
        self.assertEqual(self.engine.stream_calls, 0)
        states = [state for state, _detail in self.engine.events]
        self.assertIn("stopping", states)
        self.assertNotIn("running", states)

    def test_start_stop_race_before_worker_release_cannot_lose_thread(self):
        self.engine = ControlledEngine(block_load=True, block_notice=True)
        first_result = []
        duplicate_result = []
        stop_result = []

        first = threading.Thread(
            target=lambda: first_result.append(self.engine.start({}))
        )
        first.start()
        self.assertTrue(self.engine.notice_entered.wait(1))

        duplicate = threading.Thread(
            target=lambda: duplicate_result.append(self.engine.start({}))
        )
        stopper = threading.Thread(
            target=lambda: stop_result.append(self.engine.stop(timeout=0.05))
        )
        duplicate.start()
        stopper.start()
        self.engine.release_notice.set()

        first.join(timeout=1)
        duplicate.join(timeout=1)
        stopper.join(timeout=1)
        self.assertEqual(first_result, [True])
        self.assertEqual(duplicate_result, [False])
        self.assertTrue(self.engine.load_entered.wait(1))
        self.assertEqual(self.engine.load_calls, 1)

        self.engine.release_load.set()
        self.assertTrue(wait_until(
            lambda: self.engine.lifecycle_state == "stopped"
            and self.engine._thread is None
        ))

    def test_restart_is_allowed_after_stopped_session_has_fully_exited(self):
        self.engine = ControlledEngine(block_load=True)
        self.assertTrue(self.engine.start({}))
        self.assertTrue(self.engine.load_entered.wait(1))
        self.assertFalse(self.engine.stop(timeout=0.01))
        self.engine.release_load.set()
        self.assertTrue(wait_until(lambda: self.engine._thread is None))

        self.engine.load_entered.clear()
        self.assertTrue(self.engine.start({}))
        self.assertTrue(self.engine.stream_started.wait(1))
        self.assertTrue(wait_until(
            lambda: self.engine.lifecycle_state == "running"
        ))
        self.assertEqual(self.engine.load_calls, 2)
        self.assertTrue(self.engine.stop(timeout=1))
        self.assertTrue(wait_until(
            lambda: self.engine.lifecycle_state == "stopped"
        ))

    def test_load_failure_enters_error_and_can_be_retried(self):
        self.engine = ControlledEngine(fail_load_times=1)
        self.assertTrue(self.engine.start({}))
        self.assertTrue(wait_until(
            lambda: self.engine.lifecycle_state == "error"
            and self.engine._thread is None
        ))
        self.assertFalse(self.engine.running)

        self.assertTrue(self.engine.start({}))
        self.assertTrue(wait_until(
            lambda: self.engine.lifecycle_state == "running"
        ))
        self.assertEqual(self.engine.load_calls, 2)
        self.assertTrue(self.engine.stop(timeout=1))

    def test_stream_start_failure_enters_error(self):
        self.engine = ControlledEngine(stream_error="test input failure")
        self.assertTrue(self.engine.start({}))
        self.assertTrue(wait_until(
            lambda: self.engine.lifecycle_state == "error"
            and self.engine._thread is None
        ))
        self.assertFalse(self.engine.running)
        self.assertTrue(any(
            state == "error" and detail == "test input failure"
            for state, detail in self.engine.events
        ))

    def test_natural_stream_end_returns_to_stopped(self):
        self.engine = ControlledEngine(stream_exits=True)
        self.assertTrue(self.engine.start({}))
        self.assertTrue(wait_until(
            lambda: self.engine.lifecycle_state == "stopped"
            and self.engine._thread is None
        ))
        self.assertFalse(self.engine.running)

    def test_stop_is_idempotent_before_and_after_a_session(self):
        self.engine = ControlledEngine()
        self.assertTrue(self.engine.stop(timeout=0))
        self.assertTrue(self.engine.stop(timeout=0))
        self.assertEqual(self.engine.events, [])

        self.assertTrue(self.engine.start({}))
        self.assertTrue(wait_until(
            lambda: self.engine.lifecycle_state == "running"
        ))
        self.assertTrue(self.engine.stop(timeout=1))
        event_count = len(self.engine.events)
        self.assertTrue(self.engine.stop(timeout=0))
        self.assertEqual(len(self.engine.events), event_count)

    def test_bounded_queue_keeps_normal_items_unchanged(self):
        q = queue.Queue(maxsize=4)
        for value in range(4):
            self.assertEqual(_offer_bounded_latest(q, value, 1), [])
        self.assertEqual(list(q.queue), [0, 1, 2, 3])

    def test_bounded_queue_discards_oldest_only_after_limit(self):
        q = queue.Queue(maxsize=4)
        for value in range(4):
            q.put_nowait(value)
        dropped = _offer_bounded_latest(q, 4, 1)
        # 捨てた「中身」を返す（原文フォールバックの材料になるため）
        self.assertEqual(dropped, [0, 1, 2])
        self.assertEqual(list(q.queue), [3, 4])

    def test_production_queue_limits_leave_large_normal_headroom(self):
        buffered_audio_sec = (
            AUDIO_QUEUE_MAX_BLOCKS * WINDOW_SIZE / SAMPLE_RATE
        )
        self.assertGreaterEqual(buffered_audio_sec, 29.9)
        self.assertLess(AUDIO_QUEUE_RECOVER_BLOCKS, AUDIO_QUEUE_MAX_BLOCKS)
        self.assertGreaterEqual(TRANSLATION_QUEUE_MAX_ITEMS, 100)

    def test_translation_stop_discards_backlog_and_joins_worker(self):
        translated = []
        translating = threading.Event()
        release = threading.Event()
        self.engine = CaptionEngine(
            on_translation=lambda fid, text, fb=False, **_:
                translated.append((fid, text, fb))
        )

        def slow_translate(text):
            translating.set()
            release.wait(1)
            return "tr:" + text

        self.engine._translate = slow_translate
        self.engine._translate_on = True
        self.engine._tq = queue.Queue(maxsize=8)
        self.engine._tworker = threading.Thread(
            target=self.engine._translate_loop, daemon=True
        )
        self.engine._tworker.start()
        self.engine._tq.put_nowait((1, "current"))
        self.assertTrue(translating.wait(1))
        for fid in range(2, 8):
            self.engine._tq.put_nowait((fid, f"pending-{fid}"))

        stopped = threading.Event()
        stopper = threading.Thread(
            target=lambda: (self.engine._stop_translate_worker(), stopped.set())
        )
        stopper.start()
        time.sleep(0.03)
        self.assertFalse(stopped.is_set())
        self.assertLessEqual(self.engine._tq.qsize(), 1)

        release.set()
        stopper.join(timeout=1)
        self.assertTrue(stopped.is_set())
        self.assertIsNone(self.engine._tworker)
        self.assertIsNone(self.engine._tq)
        self.assertEqual(translated, [])


class MaskedLineTranslationTests(unittest.TestCase):
    """伏せ字を含む行は翻訳へ渡さない。

    翻訳モデルは `○` を未知の記号として文脈から適当な語で埋めるため、伏せたい語が
    別の語に化ける（zh では「2010年」、ko では「10年」など）。訳させないのが対策だが、
    **黙って落としてはいけない**。翻訳のみ表示には字幕本体が無く、通知しない行は
    画面に何も出ないため、原文へのフォールバックを検証する。
    """

    def _engine(self):
        events = []
        engine = CaptionEngine(
            on_translation=lambda fid, text, fb=False, **_:
                events.append((fid, text, fb)),
        )
        engine._translate_on = True
        engine._tq = queue.Queue(maxsize=8)
        return engine, events

    def test_masked_line_is_not_queued_and_falls_back_to_source(self):
        engine, events = self._engine()
        engine._emit_final_translation(3, "この○○○はひどい", True)
        self.assertEqual(events, [(3, "この○○○はひどい", True)])
        self.assertTrue(engine._tq.empty())      # 翻訳モデルへは渡さない

    def test_unmasked_line_goes_to_the_translation_queue(self):
        engine, events = self._engine()
        engine._emit_final_translation(4, "ふつうの行です", False)
        self.assertEqual(events, [])             # 訳は翻訳スレッドから遅れて届く
        self.assertEqual(engine._tq.get_nowait(), (4, "ふつうの行です"))

    def test_masker_changes_the_text_only_when_a_banned_word_appears(self):
        """伏せ字が適用されたかは置換の前後を比べて判定する。その前提を固定する。"""
        import wordstore
        engine = CaptionEngine()
        original = wordstore.merged_banned
        wordstore.merged_banned = lambda profile="": ["ひみつ"]
        try:
            mask = engine._build_masker({"mask_char": "○"})
        finally:
            wordstore.merged_banned = original
        self.assertEqual(mask("これはひみつです"), "これは○○○です")  # 変化する
        self.assertEqual(mask("これはふつうです"), "これはふつうです")  # 変化しない


class RefreshWordsTests(unittest.TestCase):
    """単語セットの切替を、動作中の認識へ止めずに反映する（Stream Deck・GUI 共通）。"""

    BANNED = {"": ["きょうつう"], "A": ["ひみつ"], "B": ["ないしょ"]}
    HOT = {"": [], "A": [("癒色えも", "いしきえも", None)], "B": [("癒色えも", "いしきえも", None)],
           "C": [("ステラ", "すてら", None)]}

    def setUp(self):
        import wordstore
        saved = (wordstore.merged_banned, wordstore.merged_glossary, wordstore.merged_hotwords)
        self.addCleanup(lambda: (setattr(wordstore, "merged_banned", saved[0]),
                                 setattr(wordstore, "merged_glossary", saved[1]),
                                 setattr(wordstore, "merged_hotwords", saved[2])))
        wordstore.merged_banned = lambda profile="": self.BANNED[""] + self.BANNED.get(profile, [])
        wordstore.merged_glossary = lambda profile="": [("あ", "A")] if profile == "A" else []
        wordstore.merged_hotwords = lambda profile="": list(self.HOT.get(profile, []))

    def _running_engine(self, profile):
        """認識ループの代わりに、止めるまで生きているだけのスレッドを持つエンジン"""
        engine = CaptionEngine()
        stop = threading.Event()
        self.addCleanup(stop.set)
        engine._thread = threading.Thread(target=stop.wait, daemon=True)
        engine._thread.start()
        engine._lifecycle_state = "running"
        engine._session_cfg = {"word_profile": profile, "mask_char": "○"}
        engine._hw_baked = tuple(self.HOT[profile])
        engine._build_words(engine._session_cfg)
        return engine

    def test_does_nothing_when_not_running(self):
        engine = CaptionEngine()
        self.assertIsNone(engine.refresh_words({"word_profile": "A"}))
        self.assertIsNone(engine._mask)

    def test_switch_swaps_mask_and_glossary_without_restart(self):
        engine = self._running_engine("A")
        self.assertEqual(engine._mask("ひみつとないしょ"), "○○○とないしょ")
        # 認識させる単語が同じセット同士なら再起動は要らない
        self.assertIs(engine.refresh_words({"word_profile": "B", "mask_char": "●"}), False)
        self.assertEqual(engine._mask("ひみつとないしょ"), "ひみつと●●●●")
        self.assertEqual(engine._mask("きょうつう"), "●●●●●")      # 共通は残る
        self.assertIsNone(engine._gloss)
        self.assertEqual(engine._session_cfg["word_profile"], "B")

    def test_switch_reports_restart_only_when_hotwords_change(self):
        engine = self._running_engine("A")
        self.assertIs(engine.refresh_words({"word_profile": "C"}), True)
        # 表記置換は認識モデルと違って止めずに差し替わる
        self.assertEqual(engine._replacer("すてらさん"), "ステラさん")
        self.assertIs(engine.refresh_words({"word_profile": "A"}), False)
        self.assertEqual(engine._replacer("いしきえもです"), "癒色えもです")

    def test_switch_to_common_only_clears_replacer(self):
        engine = self._running_engine("A")
        self.assertIs(engine.refresh_words({"word_profile": ""}), True)
        self.assertIsNone(engine._replacer)
        self.assertEqual(engine._mask("ひみつ"), "ひみつ")

    def test_models_without_hotword_support_never_ask_for_restart(self):
        engine = self._running_engine("A")
        engine._asr_caps = {**engine._asr_caps, "hotwords": False}
        self.assertIs(engine.refresh_words({"word_profile": "C"}), False)


class TranslationFallbackTests(unittest.TestCase):
    """訳が出せなかった行の扱い。

    翻訳のみ表示（displayMode="en"）には「字幕本体」が無く、訳が届かない行は
    画面に何も出ない。稼働中に翻訳が失敗し続けると字幕が全消失したまま
    「認識中」表示が続くため、原文へのフォールバックと警告を検証する。
    """

    def _engine(self, translate):
        events = []
        warns = []
        engine = CaptionEngine(
            on_translation=lambda fid, text, fb=False, **_:
                events.append((fid, text, fb)),
            on_warn=lambda kind, msg="", active=True:
                warns.append((kind, active)),
        )
        engine._translate = translate
        engine._translate_on = True
        engine._tq = queue.Queue(maxsize=8)
        return engine, events, warns

    def _run_once(self, engine, item):
        engine._tq.put_nowait(item)
        engine._tq.put_nowait(None)
        engine._translate_loop()

    def test_translate_failure_falls_back_to_source_text(self):
        def boom(_text):
            raise RuntimeError("translate crashed")

        engine, events, _ = self._engine(boom)
        self._run_once(engine, (7, "こわいよ"))
        self.assertEqual(events, [(7, "こわいよ", True)])

    def test_empty_translation_falls_back_to_source_text(self):
        engine, events, _ = self._engine(lambda _text: "")
        self._run_once(engine, (7, "！！！"))
        self.assertEqual(events, [(7, "！！！", True)])

    def test_successful_translation_is_not_marked_fallback(self):
        engine, events, _ = self._engine(lambda text: "en:" + text)
        self._run_once(engine, (7, "にげて"))
        self.assertEqual(events, [(7, "en:にげて", False)])

    def test_glossary_substitution_is_not_leaked_into_fallback(self):
        """英訳辞書は翻訳の前処理。失敗時に英単語混じりの原文を出さない。"""
        engine, events, _ = self._engine(lambda _text: "")
        engine._gloss = [("癒色えも", "Emo Ishiki")]
        engine._translate_sig = ("fugumt", "ja", "en")
        self._run_once(engine, (7, "癒色えもです"))
        self.assertEqual(events, [(7, "癒色えもです", True)])

    def test_glossary_also_applies_to_multilingual_translation(self):
        """英訳以外にも効かせる。M2M はラテン文字の固有名詞を音写して残すため、
        置換しないと固有名詞が消えて別の話に化ける（おるか→Oruka→오루카）。"""
        engine, events, _ = self._engine(lambda text: "ko:" + text)
        engine._gloss = [("癒色えも", "ISHIKI Emo")]
        engine._translate_sig = ("m2m", "ja", "ko")
        self._run_once(engine, (7, "癒色えもです"))
        self.assertEqual(events, [(7, "ko:ISHIKI Emoです", False)])

    def test_multilingual_translation_skips_common_nouns(self):
        """多言語訳では固有名詞（英訳が大文字始まり）だけを置換する。
        「配信→stream」まで英字にすると、正しく訳せていた語が壊れる。"""
        engine, events, _ = self._engine(lambda text: "zh:" + text)
        engine._gloss = [("癒色えも", "ISHIKI Emo"), ("配信", "stream")]
        engine._translate_sig = ("m2m", "ja", "zh")
        self._run_once(engine, (7, "癒色えもの配信です"))
        self.assertEqual(events, [(7, "zh:ISHIKI Emoの配信です", False)])

    def test_english_translation_still_uses_the_whole_glossary(self):
        """英訳は従来どおり。一般語の訳を固定する用途はそのまま残す。"""
        engine, events, _ = self._engine(lambda text: "en:" + text)
        engine._gloss = [("配信", "stream")]
        engine._translate_sig = ("fugumt", "ja", "en")
        self._run_once(engine, (7, "配信です"))
        self.assertEqual(events, [(7, "en:streamです", False)])

    def test_glossary_is_skipped_when_the_source_is_not_japanese(self):
        """辞書は「日本語表記→英訳」。中国語認識の経路では引きようがない。"""
        engine, events, _ = self._engine(lambda text: "en:" + text)
        engine._gloss = [("癒色えも", "ISHIKI Emo")]
        engine._translate_sig = ("m2m", "zh", "en")
        self._run_once(engine, (7, "癒色えもです"))
        self.assertEqual(events, [(7, "en:癒色えもです", False)])

    def test_consecutive_failures_warn_once_and_clear_on_recovery(self):
        outcomes = ["", "", "", "", "", "", "ok"]
        engine, _, warns = self._engine(lambda _t: outcomes.pop(0))
        for fid in range(len(outcomes)):
            engine._tq.put_nowait((fid, f"line-{fid}"))
        engine._tq.put_nowait(None)
        engine._translate_loop()

        self.assertEqual(warns, [("translate", True), ("translate", False)])
        self.assertEqual(engine.perf["translate_fail"], TRANSLATE_FAIL_WARN + 1)
        self.assertEqual(engine._tfail, 0)

    def test_single_failure_does_not_warn(self):
        outcomes = ["", "ok"]
        engine, _, warns = self._engine(lambda _t: outcomes.pop(0))
        for fid in range(2):
            engine._tq.put_nowait((fid, f"line-{fid}"))
        engine._tq.put_nowait(None)
        engine._translate_loop()
        self.assertEqual(warns, [])

    def test_queue_overflow_falls_back_instead_of_dropping_silently(self):
        """混雑で押し出された行にも原文を出す（訳は永遠に来ないため）。

        本番と同じ上限で確かめる。満杯になると RECOVER まで一気に間引くので、
        1回のあふれで (MAX - RECOVER) 行ぶんのフォールバックが出る。
        """
        engine, events, _ = self._engine(lambda text: text)
        engine._tq = queue.Queue(maxsize=TRANSLATION_QUEUE_MAX_ITEMS)
        for fid in range(TRANSLATION_QUEUE_MAX_ITEMS):
            engine._queue_translation(fid, f"line-{fid}")
        self.assertEqual(events, [])          # 満杯になるまでは何も捨てない

        engine._queue_translation(TRANSLATION_QUEUE_MAX_ITEMS, "overflowing")
        n = TRANSLATION_QUEUE_MAX_ITEMS - TRANSLATION_QUEUE_RECOVER_ITEMS
        self.assertEqual([(fid, text, fb) for fid, text, fb in events],
                         [(i, f"line-{i}", True) for i in range(n)])
        self.assertEqual(engine.perf["translate_dropped"], n)

    def test_translation_off_emits_nothing(self):
        engine, events, _ = self._engine(lambda text: "en:" + text)
        engine._translate_on = False
        self._run_once(engine, (7, "にげて"))
        self.assertEqual(events, [])


class CaptionBlackoutInvariantTests(unittest.TestCase):
    """字幕が無言で消えないための、コンポーネントをまたぐ不変条件。"""

    def test_overlay_pending_limit_exceeds_engine_translation_queue(self):
        """オーバーレイの翻訳待ち上限は、エンジンの翻訳キュー上限より大きいこと。

        小さいと、訳が届く前に待ち行が捨てられ「訳が来ても表示先が無い」状態に
        なる。翻訳のみ表示では、そのまま字幕が出ないまま固定される（v0.9.0で
        PENDING_MAX=64 < キュー128 だった）。
        """
        import os
        import re
        path = os.path.join(os.path.dirname(os.path.dirname(__file__)),
                            "overlay.html")
        with open(path, encoding="utf-8") as f:
            html = f.read()
        m = re.search(r"const PENDING_MAX = (\d+);", html)
        self.assertIsNotNone(m, "overlay.html の PENDING_MAX が見つからない")
        self.assertGreater(int(m.group(1)), TRANSLATION_QUEUE_MAX_ITEMS)

    def test_translation_recover_target_leaves_room_below_limit(self):
        self.assertLess(TRANSLATION_QUEUE_RECOVER_ITEMS,
                        TRANSLATION_QUEUE_MAX_ITEMS)


class _RecordingModel:
    """decode に渡されたサンプル数だけ覚えるダミー認識器"""

    def __init__(self):
        self.decoded_len = None

    class _Stream:
        def __init__(self, owner):
            self._owner = owner

        def accept_waveform(self, sample_rate, samples):
            self._owner.decoded_len = len(samples)

        @property
        def result(self):
            return type("R", (), {"text": " ok "})()

    def create_stream(self):
        return self._Stream(self)

    def decode_stream(self, stream):
        pass


class RecognizePaddingTests(unittest.TestCase):
    """無音パディングはモデルの caps["pad"] で切り替わる。

    SenseVoice にパディングを入れると感情ラベルが全て EMO_UNKNOWN に潰れ、
    数字まわりに余分な空白も入るため、素の発話を渡さなければならない。
    """

    def _decode_len(self, caps):
        engine = CaptionEngine()
        engine._model = _RecordingModel()
        engine._asr_caps = caps
        engine._recognize(np.zeros(SAMPLE_RATE, dtype=np.float32))
        return engine._model.decoded_len

    def test_k2_keeps_the_silence_padding(self):
        expected = SAMPLE_RATE + 2 * int(CaptionEngine.PAD_SECONDS * SAMPLE_RATE)
        self.assertEqual(self._decode_len({"pad": True}), expected)

    def test_sensevoice_receives_the_raw_utterance(self):
        self.assertEqual(self._decode_len({"pad": False}), SAMPLE_RATE)

    def test_unknown_model_falls_back_to_padding(self):
        expected = SAMPLE_RATE + 2 * int(CaptionEngine.PAD_SECONDS * SAMPLE_RATE)
        self.assertEqual(self._decode_len({}), expected)

    def test_registry_marks_sensevoice_as_unpadded_and_needing_numnorm(self):
        import asr_model

        self.assertTrue(asr_model.MODELS["k2-ja"]["caps"]["pad"])
        self.assertFalse(asr_model.MODELS["sensevoice"]["caps"]["pad"])
        # 句読点は内蔵、数字は漢数字で出るので numnorm を通す必要がある
        self.assertTrue(asr_model.MODELS["sensevoice"]["caps"]["punct"])
        self.assertFalse(asr_model.MODELS["sensevoice"]["caps"]["itn"])


class TranslateSignatureTests(unittest.TestCase):
    """翻訳経路の再ロード判定。翻訳OFF（plan=None）で落ちないこと。"""

    def test_returns_none_when_translation_is_off(self):
        # v0.9.5 で踏んだ回帰: plan に直接 tuple を足して
        # 「unsupported operand type(s) for +: 'NoneType' and 'tuple'」で起動不能に。
        # 翻訳は既定OFFなので、ほぼ全ユーザーが初回起動で踏む状態だった
        self.assertIsNone(_translate_signature(None, "int8"))

    def test_includes_precision_for_fugumt(self):
        # 英訳は高精度モードで精度が変わるので積み直しが要る
        self.assertEqual(_translate_signature(("fugumt", "ja", "en"), "int8"),
                         ("fugumt", "ja", "en", "int8"))
        self.assertEqual(_translate_signature(("fugumt", "ja", "en"), "fp32"),
                         ("fugumt", "ja", "en", "fp32"))

    def test_excludes_precision_for_other_engines(self):
        # M2M は変換時点で int8。精度を切り替えても積み直す必要がない
        self.assertEqual(_translate_signature(("m2m", "ja", "zh"), "fp32"),
                         ("m2m", "ja", "zh"))
        self.assertEqual(_translate_signature(("opencc", "zh", "zh_tw"), "fp32"),
                         ("opencc", "zh", "zh_tw"))


class FinalOnlyTests(unittest.TestCase):
    """「確定した字幕だけ表示する」= 途中経過（薄文字）を作らない設定。

    表示を止めるだけでなく末尾デコードごと省くため、CPU負荷も下がる。
    最長時間での強制確定（vad.flush）は従来どおり効く必要がある。
    """

    def test_skips_the_partial_when_final_only(self):
        self.assertFalse(_should_emit_partial(
            {"final_only": True}, SAMPLE_RATE, 0, 100))

    def test_emits_the_partial_by_default(self):
        self.assertTrue(_should_emit_partial({}, SAMPLE_RATE, 0, 100))
        self.assertTrue(_should_emit_partial(
            {"final_only": False}, SAMPLE_RATE, 0, 100))

    def test_waits_until_enough_new_audio_arrived(self):
        # 前回から gap ぶん貯まるまでは出さない（適応スロットリング）
        self.assertFalse(_should_emit_partial({}, SAMPLE_RATE, SAMPLE_RATE - 10, 100))

    def test_ignores_utterances_shorter_than_the_minimum(self):
        self.assertFalse(_should_emit_partial({}, int(0.2 * SAMPLE_RATE), 0, 100))

    def test_default_config_keeps_the_partial_on(self):
        import app_server

        self.assertIs(app_server.DEFAULT_CONFIG["final_only"], False)


class AuxPrecisionTests(unittest.TestCase):
    """句読点BERT・英訳モデルの精度は認識モデルの「高精度モード」に揃える。

    句読点int8は fp32 比で常駐 -236MB・約2倍速（判定は89.5%一致・不一致の7割は
    文末「。」の欠落）、英訳int8は -170MB・3倍速（訳文は62%一致だが品質は互角）。
    fp32 を選ぶ人のために両方を残し、1つの設定でまとめて切り替える。
    """

    def test_high_accuracy_mode_uses_the_fp32_punctuator(self):
        self.assertEqual(_aux_precision({"precision": "fp32"}), "fp32")

    def test_default_and_fast_asr_use_int8(self):
        self.assertEqual(_aux_precision({}), "int8")
        self.assertEqual(_aux_precision({"precision": "int8-fp32"}), "int8")
        self.assertEqual(_aux_precision({"precision": "int8"}), "int8")

    def test_model_file_maps_precision_and_falls_back_to_int8(self):
        import punct

        self.assertEqual(punct.model_file("fp32"), "punct_bert.onnx")
        self.assertEqual(punct.model_file("int8"), "punct_bert.int8.onnx")
        # 設定ファイルが壊れていても字幕は出し続ける（軽い方へ倒す）
        self.assertEqual(punct.model_file("bogus"), "punct_bert.int8.onnx")

    def test_translation_backend_maps_precision_to_compute_type(self):
        import translate

        # CTranslate2 は実行時に精度を選べる（モデルの再変換は不要）
        self.assertEqual(translate._COMPUTE_TYPE["int8"], "int8_float32")
        self.assertEqual(translate._COMPUTE_TYPE["fp32"], "float32")

    def test_download_estimate_follows_the_selected_precision(self):
        import engine as engine_mod

        self.assertEqual(engine_mod._MODEL_SIZES_MB["punct_int8"], 109)
        self.assertLess(engine_mod._MODEL_SIZES_MB["punct_int8"],
                        engine_mod._MODEL_SIZES_MB["punct"])


class MultiTranslationTests(unittest.TestCase):
    """翻訳先を複数にしたとき（#11 複数翻訳の同時表示）の経路と通知の順番"""

    def test_targets_fall_back_to_the_single_legacy_key(self):
        self.assertEqual(translate_targets({"translate_lang": "ko"}), ["ko"])
        self.assertEqual(translate_targets({}), ["en"])
        self.assertEqual(translate_targets({"translate_langs": [], "translate_lang": "zh"}), ["zh"])

    def test_targets_drop_unknown_and_duplicates_and_cap_at_three(self):
        self.assertEqual(
            translate_targets({"translate_langs": ["en", "xx", "en", "zh", "ko", "id"]}),
            ["en", "zh", "ko"])
        self.assertEqual(translate_targets({"translate_langs": ["xx"]}), ["en"])

    def test_portuguese_and_spanish_are_regular_targets(self):
        self.assertEqual(translate_targets({"translate_langs": ["pt", "es"]}), ["pt", "es"])
        engine = CaptionEngine()
        self.assertEqual(engine._translate_plan({"translate": True}, "pt"), ("m2m", "ja", "pt"))

    def test_unsupported_extra_langs_pass_only_when_listed(self):
        # 非保証の裏口（config.json の translate_extra_langs）。書いていなければ従来どおり捨てる
        self.assertEqual(translate_targets({"translate_langs": ["th", "en"]}), ["en"])
        cfg = {"translate_langs": ["th", "en"], "translate_extra_langs": ["th"]}
        self.assertEqual(translate_targets(cfg), ["th", "en"])
        self.assertEqual(CaptionEngine()._translate_plan({**cfg, "translate": True}, "th"),
                         ("m2m", "ja", "th"))

    def test_extra_langs_reject_codes_m2m_does_not_have(self):
        # M2M-100 に無いコード・正式対応の言語・重複・型違いは裏口から入れない
        self.assertEqual(
            extra_translate_langs({"translate_extra_langs":
                                   ["xx", "zh_tw", "ko", "vi", "vi", 3, "TH"]}),
            ["vi"])
        self.assertEqual(extra_translate_langs({"translate_extra_langs": "th"}), [])

    def test_plans_skip_the_source_language_but_keep_display_order(self):
        engine = CaptionEngine()
        cfg = {"translate": True, "asr_model": "sensevoice", "asr_lang": "zh",
               "translate_langs": ["zh", "ja", "zh_tw"]}
        self.assertEqual(engine._translate_plans(cfg), [
            (1, "ja", ("m2m", "zh", "ja")),
            (2, "zh_tw", ("opencc", "zh", "zh_tw")),
        ])

    def test_plans_for_japanese_input_mix_fugumt_and_m2m(self):
        engine = CaptionEngine()
        cfg = {"translate": True, "translate_langs": ["en", "zh", "ko"]}
        self.assertEqual([p for _, _, p in engine._translate_plans(cfg)], [
            ("fugumt", "ja", "en"), ("m2m", "ja", "zh"), ("m2m", "ja", "ko")])

    def _engine_with_routes(self, routes):
        events = []
        engine = CaptionEngine(
            on_translation=lambda fid, text, fb=False, lang="", order=0:
                events.append((lang, order, text, fb)))
        engine._set_routes(routes, None)
        engine._translate_on = True
        engine._tq = queue.Queue(maxsize=8)
        return engine, events

    @staticmethod
    def _route(lang, order, eng, fn, **kw):
        r = {"lang": lang, "order": order, "sig": (eng, "ja", lang), "fn": fn,
             "share": None, "base": None, "post": None}
        r.update(kw)
        return r

    def test_primary_is_sent_first_then_lighter_languages(self):
        routes = [self._route("ko", 0, "m2m", lambda t: "ko:" + t),
                  self._route("zh", 1, "m2m", lambda t: "zh:" + t),
                  self._route("en", 2, "fugumt", lambda t: "en:" + t)]
        engine, events = self._engine_with_routes(routes)
        engine._tq.put_nowait((1, "こんにちは"))
        engine._tq.put_nowait(None)
        engine._translate_loop()
        self.assertEqual(events, [("ko", 0, "ko:こんにちは", False),
                                  ("en", 2, "en:こんにちは", False),
                                  ("zh", 1, "zh:こんにちは", False)])

    def test_chinese_variants_share_one_m2m_translation(self):
        calls = []
        def base(t):
            calls.append(t)
            return "简体"
        share = ("m2m", "ja", "zh")
        routes = [self._route("zh", 0, "m2m", None, share=share, base=base,
                              post=lambda z: z),
                  self._route("zh_tw", 1, "m2m", None, share=share, base=base,
                              post=lambda z: z + "(tw)")]
        engine, events = self._engine_with_routes(routes)
        engine._tq.put_nowait((1, "テスト"))
        engine._tq.put_nowait(None)
        engine._translate_loop()
        self.assertEqual(calls, ["テスト"])           # M2M は1回だけ
        self.assertEqual(events, [("zh", 0, "简体", False),
                                  ("zh_tw", 1, "简体(tw)", False)])

    def test_one_failed_language_falls_back_without_hiding_the_others(self):
        routes = [self._route("en", 0, "fugumt", lambda t: "en:" + t),
                  self._route("ko", 1, "m2m", lambda t: "")]
        engine, events = self._engine_with_routes(routes)
        engine._tq.put_nowait((1, "くしゃみ"))
        engine._tq.put_nowait(None)
        engine._translate_loop()
        self.assertEqual(events, [("en", 0, "en:くしゃみ", False),
                                  ("ko", 1, "くしゃみ", True)])

    def test_masked_line_falls_back_for_every_language(self):
        routes = [self._route("en", 0, "fugumt", lambda t: "en:" + t),
                  self._route("zh", 1, "m2m", lambda t: "zh:" + t)]
        engine, events = self._engine_with_routes(routes)
        engine._emit_final_translation(3, "この○○○はひどい", True)
        self.assertEqual(events, [("en", 0, "この○○○はひどい", True),
                                  ("zh", 1, "この○○○はひどい", True)])
        self.assertTrue(engine._tq.empty())


if __name__ == "__main__":
    unittest.main()
