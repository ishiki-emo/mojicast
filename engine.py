"""
字幕エンジン（GUI用）

transcribe_stream.py の疑似ストリーミング処理を、開始/停止できるクラスに再構成。
認識結果はコールバックで通知する（表示は呼び出し側の責務）。

コールバック:
    on_partial(text)       認識途中（生テキスト）
    on_final(text, fid)    確定（単語置換・句読点適用済み）。fid は行の通し番号
    on_level(rms)          マイク入力レベル 0.0-1.0（約100ms間隔）
    on_state(state, detail) loading / ready / running / stopped / error
    on_translation(fid, text, fallback, lang=, order=) 確定行の訳（別スレッドで遅れて
                           届く。fid で行に対応）。訳を出せなかった行は fallback=True で
                           原文を渡す（翻訳のみ表示で画面が空になるのを防ぐ）。翻訳先が
                           複数なら言語ごとに届く。order は表示順（0 が主言語）
    on_sound_event(group, score, speaker) 音イベント検出（笑い・拍手等。soundfx.py）
    on_warn(kind, message, active) 配信を止めない異常の通知（active=False で解除）。
                           kind: "translate" / "audio"
"""
import os
import time
import queue
import threading
from datetime import datetime

import numpy as np

from apppaths import BASE, DATA_BASE
import platform_compat
import wordstore
from numnorm import normalize_numbers

SAMPLE_RATE = 16000
WINDOW_SIZE = 512
VAD_MIN_SPEECH_SEC = 0.15  # 短い相づちを通す（0.25秒との比較: bench/short_speech_results.json）
PARTIAL_WINDOW_SEC = 6.0   # 途中経過(薄文字)がデコードする末尾の秒数
VAD_MODEL_PATH = os.path.join(BASE, "silero_vad.onnx")

# 過負荷やデバイス異常時にもメモリを無制限に使わないための待ち行列上限。
# 音声は約30秒、翻訳は128発話ぶんを保持する。通常配信では到達しない余裕を
# 持たせ、到達時だけ古い待ちデータを整理して「ライブ」へ追いつかせる。
AUDIO_QUEUE_MAX_BLOCKS = max(1, int(30 * SAMPLE_RATE / WINDOW_SIZE))
AUDIO_QUEUE_RECOVER_BLOCKS = AUDIO_QUEUE_MAX_BLOCKS // 2
TRANSLATION_QUEUE_MAX_ITEMS = 128
TRANSLATION_QUEUE_RECOVER_ITEMS = 96

# 「動いているのに字幕が出ない」を配信者へ知らせるためのしきい値。
# 翻訳のみ表示では訳が出ない＝画面が空なので、無言で続けさせない。
TRANSLATE_FAIL_WARN = 5      # 英訳がこの本数だけ連続で失敗したら警告する
AUDIO_STALL_SEC = 5.0        # 開いているのに音声が届かない時間の上限（＝入力の無言死）
AUDIO_STALL_RETRY_SEC = 3.0  # 無言死を検知してからストリームを開き直す間隔

# 初回DLの進捗表示に使う、各モデルのおおよそのDLサイズ（MB）
_MODEL_SIZES_MB = {
    "asr": 739,           # ReazonSpeech k2 v2
    "asr_sv": 240,        # SenseVoice small（int8＋語彙）
    "punct": 364,         # 句読点BERT fp32（高精度モード時）
    "punct_int8": 109,    # 句読点BERT int8（既定）
    "translate": 124,     # FuguMT（CTranslate2変換済み＋SentencePiece）
    "translate_zh": 470,  # M2M-100 418M（CT2 int8＋SentencePiece）
    "soundfx": 27,        # 音イベント分類（AudioSet zipformer int8＋ラベル）
}


PARTIAL_MIN_SEC = 0.3      # これより短い発話には途中経過を出さない


def _should_emit_partial(cfg, cur_len, last_len, gap):
    """発話中の途中経過（薄文字）を作るか。

    「確定した字幕だけ表示する」（final_only）がONなら作らない。表示を止める
    だけでなく末尾デコードごと省けるので、CPU負荷も下がる。それ以外は前回から
    gap ぶんの新規音声が貯まり、かつ発話が最小長を超えたときだけ作る。
    """
    if cfg.get("final_only", False):
        return False
    return (cur_len - last_len >= gap
            and cur_len >= int(PARTIAL_MIN_SEC * SAMPLE_RATE))


def _translate_signature(plan, aux_precision):
    """翻訳経路の再ロード判定に使うシグネチャ。

    FuguMT(英訳)は「高精度モード」で精度が変わるため sig に含める。M2M系は
    変換時点で int8 なので対象外。**翻訳OFF（plan=None）では None を返す**
    ＝ plan に直接足すと NoneType + tuple で落ちる（v0.9.5で踏んだ）。
    """
    if plan is None:
        return None
    return plan + ((aux_precision,) if plan[0] == "fugumt" else ())


TRANSLATE_LANGS = ("en", "zh", "zh_tw", "zh_hk", "id", "pt", "es", "ja", "ko", "tr")
MAX_TRANSLATE_TARGETS = 3   # 同時に出す翻訳先の上限（画面の段数とCPU負荷の兼ね合い）

_TRANS_LABEL = {"en": "英訳", "zh": "中国語（簡体字）訳",
                "zh_tw": "中国語（台湾繁体字）訳", "zh_hk": "中国語（香港繁体字）訳",
                "ja": "日本語訳", "ko": "韓国語訳", "id": "インドネシア語訳",
                "pt": "ポルトガル語訳", "es": "スペイン語訳", "tr": "トルコ語訳"}


def extra_translate_langs(cfg):
    """非保証の追加翻訳先（config.json の translate_extra_langs）。

    画面には出さない裏口。M2M-100 が持つ言語コードなら何でも翻訳先にできるが、
    品質は測っていない（例: タイ語は月を取り違える・実測 2026-10-17）。
    M2M-100 に無いコード・正式対応済みの言語・重複は捨てる。
    """
    raw = cfg.get("translate_extra_langs")
    if not isinstance(raw, list) or not raw:
        return []
    from translate import M2M_LANG_CODES
    out = []
    for lang in raw:
        if (isinstance(lang, str) and lang in M2M_LANG_CODES
                and lang not in TRANSLATE_LANGS and lang not in out):
            out.append(lang)
    return out


def translate_targets(cfg):
    """翻訳先の一覧（表示順・先頭が主言語）。

    複数指定の translate_langs を優先し、無ければ従来の単一 translate_lang を使う
    （v0.9.x までの設定はそのまま1言語として動く）。未知の値・重複は捨て、
    上限 MAX_TRANSLATE_TARGETS 個まで。translate_extra_langs に書いた言語も通す。
    """
    langs = cfg.get("translate_langs")
    if not isinstance(langs, list) or not langs:
        langs = [cfg.get("translate_lang", "en")]
    allowed = TRANSLATE_LANGS + tuple(extra_translate_langs(cfg))
    out = []
    for lang in langs:
        if lang in allowed and lang not in out:
            out.append(lang)
    return out[:MAX_TRANSLATE_TARGETS] or ["en"]


def _route_cost(route):
    """翻訳の実行順を決める重さの目安（OpenCC ≪ FuguMT ≪ M2M、M2M の韓国語はビーム4で最重）"""
    eng = route["sig"][0]
    if eng == "opencc":
        return 0
    if eng == "fugumt":
        return 1
    return 3 if route["lang"] == "ko" else 2


def _exec_order(routes):
    """1行ぶんの翻訳を回す順番。主言語（order=0）を必ず先頭にし、残りは軽い順。

    翻訳のみ表示では主言語の訳が字幕の本文になり、他の言語はその行の下に付く。
    主言語が先に届けば、後続の言語は必ず付け先の行を見つけられる。
    """
    head = [r for r in routes if r["order"] == 0]
    rest = sorted((r for r in routes if r["order"] != 0), key=_route_cost)
    return head + rest


def _aux_precision(cfg):
    """句読点BERT・英訳モデルの精度は認識モデルの設定に揃える。

    設定の「高精度モード」（precision=fp32）で3つまとめて高精度側へ切り替わる。
    中国語訳などの M2M-100 は変換時点で int8 量子化済みのため対象外。
    """
    return "fp32" if cfg.get("precision", "int8-fp32") == "fp32" else "int8"


def _offer_bounded_latest(q, item, recover_to):
    """上限までは通常追加し、満杯時だけ古い項目を整理して最新を入れる。

    戻り値は破棄した項目のリスト（件数は len で取れる）。リアルタイム処理の
    producer をブロックしない。捨てた項目を返すのは、翻訳キューの間引きで
    「訳が永遠に来ない行」が生まれるため。呼び出し側がその行を原文へ
    フォールバックさせられるようにする。
    """
    try:
        q.put_nowait(item)
        return []
    except queue.Full:
        pass

    target = max(0, min(int(recover_to), q.maxsize - 1))
    dropped = []
    while q.qsize() > target:
        try:
            dropped.append(q.get_nowait())
        except queue.Empty:
            break

    try:
        q.put_nowait(item)
    except queue.Full:
        # 複数producerが同時に補充した場合は、今回の最新項目を無理に
        # ブロックしてまで入れない。いずれにせよメモリ上限は維持される。
        dropped.append(item)
    return dropped


def _hub_dir():
    """HFキャッシュの hub ディレクトリ（凍結時は exe隣 models/hub、開発時はユーザキャッシュ）"""
    home = os.environ.get("HF_HOME") or os.path.join(
        os.path.expanduser("~"), ".cache", "huggingface")
    return os.path.join(home, "hub")


def _dir_size_mb(path):
    total = 0
    for root, _, files in os.walk(path):
        for f in files:
            try:
                # lstat: symlinkは実体を辿らず数える。HFキャッシュ(mac/Linux)は
                # blobs実体 + snapshotsリンクの構造で、getsizeだとDL量が
                # 約2倍に見える（進捗が推定を大きく超過して99%に張り付く）
                total += os.lstat(os.path.join(root, f)).st_size
            except OSError:
                pass
    return total / 1e6


class CaptionEngine:
    def __init__(self, on_partial=None, on_final=None,
                 on_level=None, on_state=None, on_translation=None,
                 on_sound_event=None, on_warn=None):
        self.on_partial = on_partial or (lambda t, spk="": None)
        self.on_final = on_final or (lambda t, fid, spk="": None)
        self.on_level = on_level or (lambda v, spk="": None)
        self.on_state = on_state or (lambda s, d="": None)
        self.on_translation = on_translation or (
            lambda fid, t, fb=False, lang="", order=0: None)
        self.on_sound_event = on_sound_event or (lambda g, s, spk="": None)
        self.on_warn = on_warn or (lambda kind, msg="", active=True: None)
        self._rec_lock = threading.Lock()   # 単一Recognizerへの decode を直列化（2話者共有）
        self._fid_lock = threading.Lock()   # fid採番の排他（話者をまたいで一意に）
        self._translate_on = False
        self._stream_error = None           # ストリームスレッドで起きた致命的エラー
        self._model = None
        self._model_sig = None      # (precision, hotwords mtime, score) 変更検知
        self._replacer = None
        self._punct = None
        self._sfx_tagger = None     # 音イベント分類器（sound_fx 無効時 None）
        # 翻訳先ごとの経路 [{lang, order, sig, fn, share, base, post}]（表示順）。
        # _translate / _translate_sig は主言語（先頭）の経路を指す従来の名前
        self._routes = []
        self._routes_sig = None     # ロード済み経路一式（再ロード判定）
        self._translate = None      # 主言語の翻訳関数（無効時 None。ロード済みなら再利用）
        self._translate_sig = None  # 主言語の翻訳経路 (engine, src, tgt)
        self._asr_caps = {"hotwords": True, "punct": False, "itn": False,
                          "spaces": False, "multilang": False,
                          "pad": True}  # 既定=k2
        self._tq = None             # 翻訳ジョブのキュー
        self._tworker = None        # 翻訳ワーカースレッド
        self._tfail = 0             # 英訳の連続失敗数（警告の発火・解除に使う）
        self._twarned = False       # 英訳の警告を出している最中か
        self._fid = 0               # 確定行の通し番号（英訳の対応付け用）
        self._logf = None           # 文字起こしログのファイルハンドル（無効時 None）
        self._mask = None           # 禁止ワードの伏せ字化関数（無効時 None）
        self._gloss = None          # 英訳辞書 [(表記, 英訳)]（無効時 None）
        # 伏せ字・固定訳・表記置換は動作中に差し替える（refresh_words）。認識ループは
        # 1発話ごとに属性を1回だけ読むので、作り直しと代入の組だけを排他する
        self._words_lock = threading.Lock()
        self._session_cfg = None    # 動作中セッションの設定（単語セット名を差し替える）
        self._hw_baked = None       # 認識モデルに焼き込んだ「認識させる単語」
        self._load_warn = ""        # 直近ロードの非致命的警告（英訳/句読点の失敗）
        self._thread = None
        self._stop = threading.Event()
        # running だけではモデルロード中を表現できず、同時に start() が来ると
        # 複数のモデルロードスレッドを起動できてしまう。ライフサイクル全体を
        # 同じロックで管理し、開始・停止要求を直列化する。
        self._state_lock = threading.RLock()
        self._lifecycle_state = "stopped"
        self.running = False
        self.perf = self._fresh_perf()   # デコード計測（/api/perf 用）

    @staticmethod
    def _fresh_perf():
        # *_dropped と audio_overflow は「追いつけずに捨てた量」。0 以外なら
        # 字幕が歯抜けになっているので、コックピットから見えるようにする。
        return {"partial_n": 0, "partial_ms": 0.0,
                "final_n": 0, "final_ms": 0.0,
                "audio_dropped": 0, "audio_overflow": 0,
                "translate_dropped": 0, "translate_fail": 0,
                "since": time.time()}

    # ---------------- 文字起こしログ ----------------

    def _open_log(self, cfg):
        """セッション開始時に logs/日付/日付時刻.log を開く（無効・失敗時は None のまま）"""
        self._logf = None
        if not cfg.get("save_log", True):
            return
        try:
            now = datetime.now()
            d = os.path.join(DATA_BASE, "logs", now.strftime("%Y-%m-%d"))
            os.makedirs(d, exist_ok=True)
            path = os.path.join(d, now.strftime("%Y-%m-%d_%H%M%S") + ".log")
            self._logf = open(path, "a", encoding="utf-8")
        except OSError:
            self._logf = None       # 書けなくても認識は続行

    def _log_final(self, text, speaker=""):
        """確定行を [発言時刻] (話者) 本文 で追記（例外は握りつぶす）"""
        if self._logf is None:
            return
        try:
            ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            who = f"[{speaker}] " if speaker else ""
            self._logf.write(f"[{ts}] {who}{text}\n")
            self._logf.flush()      # クラッシュしても残るよう都度フラッシュ
        except OSError:
            pass

    def _close_log(self):
        if self._logf is not None:
            try:
                self._logf.close()
            except OSError:
                pass
            self._logf = None

    # ---------------- 禁止ワードの伏せ字化 ----------------

    def _build_masker(self, cfg):
        """禁止ワード（共通＋プロファイル合成）を伏せ字化する関数を返す（語が無ければ None）"""
        words = wordstore.merged_banned(cfg.get("word_profile", ""))
        words = sorted(set(words), key=len, reverse=True)  # 長い語から置換
        if not words:
            return None
        ch = (cfg.get("mask_char") or "○").strip() or "○"
        ch = ch[0]                                          # 伏せ字は1文字だけ使う
        def mask(text):
            for w in words:
                if w in text:
                    text = text.replace(w, ch * len(w))     # 文字数ぶん繰り返す
            return text
        return mask

    # ---------------- 英訳辞書（グロッサリ） ----------------

    def _build_glossary(self, cfg):
        """英訳辞書（共通＋プロファイル合成）を読み込む。翻訳前に日本語側で英訳語へ
        置換すると、NMTはラテン文字の固有名詞をそのまま英文へ通すため、
        固有名詞の訳を固定できる。無ければ None。"""
        pairs = wordstore.merged_glossary(cfg.get("word_profile", ""))
        if not pairs:
            return None
        pairs.sort(key=lambda p: len(p[0]), reverse=True)   # 長い表記から置換
        return pairs

    @staticmethod
    def _hotword_entries(cfg):
        """認識させる単語（共通＋使用中プロファイル）＋ボイスコマンドのウェイクワード"""
        hw_entries = (wordstore.merged_hotwords(cfg.get("word_profile", ""))
                      if cfg.get("use_hotwords", True) else [])
        # ボイスコマンドのウェイクワードも認識誘導へ（かな表記なら誤変換が減る）。
        # sig に含まれるため、ウェイクワード変更はASR再ロードで反映される。
        if cfg.get("vc_enabled"):
            hw_entries = hw_entries + [(w, w, None) for w in
                                       (str(x).strip() for x in
                                        cfg.get("vc_wake") or []) if w]
        return hw_entries

    def _build_words(self, cfg):
        """伏せ字・固定訳・表記置換を cfg の単語セットで作り直す（排他は呼び出し側）"""
        self._mask = self._build_masker(cfg)
        self._gloss = self._build_glossary(cfg)
        hw_entries = self._hotword_entries(cfg)
        if hw_entries:
            from vocab import build_replacer
            # 表記置換はどのモデルでも有効（認識誘導の有無に関係なく本文を置き換える）
            self._replacer = build_replacer(hw_entries)
        else:
            self._replacer = None
        return hw_entries

    def refresh_words(self, cfg):
        """単語セットの切替・保存を、動作中の認識へ止めずに反映する。

        伏せ字・固定訳・表記置換は次の発話から新しいセットで動く。認識させる単語
        （認識誘導）だけは認識モデルに焼き込むので、次の開始まで前のまま。
        戻り値: 動作中でなければ None（次の開始で全部読む）。動作中なら
        「認識させる単語の反映に再起動が要るか」。
        """
        with self._state_lock:
            alive = self._thread is not None and self._thread.is_alive()
            session = self._session_cfg
            if not alive or session is None or self._lifecycle_state not in ("starting", "running"):
                return None
        with self._words_lock:
            # セッションの設定（認識ループと同じ dict）も書き換える。ロード中の
            # 切替でも、このあと _run が組み立てる伏せ字などは新しいセットで作られる
            session["word_profile"] = cfg.get("word_profile", "")
            session["mask_char"] = cfg.get("mask_char")   # 伏せ字の文字も単語の画面で変わる
            hw_entries = self._build_words(session)
        return bool(self._asr_caps.get("hotwords")
                    and tuple(hw_entries) != self._hw_baked)

    # ---------------- モデルロード ----------------

    @staticmethod
    def _load_punct(punct, precision):
        """句読点モデルをロードする。戻り値は警告文（無ければ空文字）。

        int8 は VNNI 非搭載のCPUで積和が飽和し、全文字に句点を打つ壊れ方をする
        （v0.9.5 で報告）。開発機では再現せず、利用者からの問い合わせでしか
        分からない。fp32 なら動くので、自己診断に落ちたらそちらへ自動で切り替える。
        黙って切り替えるとメモリが増えた理由が分からなくなるため、警告は出す。

        大多数のPCでは int8 のまま（メモリ +147MB / 5.9ms per文）。fp32 は
        +367MB / 11.7ms per文 なので、既定を fp32 にはせず壊れた環境だけ寄せる。
        """
        if punct.loaded_precision() not in (None, precision):
            punct.unload()   # 精度切替: 旧モデルを先に返してピークを抑える
        try:
            punct.load_punctuator(precision=precision)
            return ""
        except Exception as e:
            # 自己診断落ち以外（ファイル不足・DL失敗等）は精度を変えても直らない
            if type(e).__name__ != "SelfTestFailed" or precision == "fp32":
                raise
            punct.unload()
            punct.load_punctuator(precision="fp32")
            return ("このPCでは句読点を高精度モードで動かしています"
                    "（int8では正しく動かないため・メモリ +220MB）")

    def _log_load_error(self, name):
        """付加機能（句読点/英訳）のロード失敗時に traceback を logs/ へ残す。
        GUIには短い警告しか出せないため、テスターからの報告調査はこのログで行う。"""
        try:
            import traceback
            d = os.path.join(DATA_BASE, "logs")
            os.makedirs(d, exist_ok=True)
            ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            with open(os.path.join(d, "load_error.log"), "a",
                      encoding="utf-8") as f:
                f.write(f"[{ts}] {name} のロードに失敗\n")
                f.write(traceback.format_exc() + "\n")
        except OSError:
            pass                    # ログが書けなくても本体は続行

    def _translate_plans(self, cfg):
        """翻訳先ごとの経路 → [(表示順, 翻訳先, plan)]。原文=翻訳先の言語は除く。

        表示順は translate_targets の並び（0 が主言語）。除いた言語があっても
        順番は詰めない＝設定画面で選んだ並びと字幕の段の対応を崩さない。
        """
        if not cfg.get("translate", False):
            return []
        out = []
        for order, tgt in enumerate(translate_targets(cfg)):
            plan = self._translate_plan(cfg, tgt)
            if plan is not None:
                out.append((order, tgt, plan))
        return out

    def _translate_plan(self, cfg, tgt=None):
        """cfg から翻訳経路を決める → ("fugumt"|"m2m"|"opencc", 原文言語, 翻訳先) / 不要なら None

        原文言語は通常 ja。SenseVoiceで認識言語を明示している場合はそれに合わせる
        （例: 中国語認識＋英訳 → M2Mの zh→en）。原文=翻訳先のときは None（翻訳不要）。
        tgt 省略時は主言語（translate_targets の先頭）。
        """
        if not cfg.get("translate", False):
            return None
        if tgt is None:
            tgt = translate_targets(cfg)[0]
        src = "ja"
        if cfg.get("asr_model", "k2-ja") == "sensevoice":
            al = cfg.get("asr_lang", "auto")
            if al not in ("auto", "ja"):
                src = al
        if src == "yue":
            src = "zh"   # M2M-100は広東語非対応。書き起こしは中文字なのでzh扱いで翻訳
        if src == tgt:
            return None
        # SenseVoiceの中国語認識結果を台湾／香港表記へ整えるだけなら、
        # 翻訳モデルを通さずOpenCCの地域表記変換だけを使う。
        if src == "zh" and tgt in ("zh_tw", "zh_hk"):
            return ("opencc", src, tgt)
        eng = "fugumt" if (src, tgt) == ("ja", "en") else "m2m"
        return (eng, src, tgt)

    def _load_route(self, order, tgt, plan, aux_prec):
        """1言語ぶんの翻訳経路をロードして route dict を返す（失敗は例外）。

        中国語の簡体字・台湾・香港は M2M の簡体字訳が共通の素材で、地域表記は
        OpenCC の後処理だけの違い。share/base/post に分けておき、同じ行で複数の
        表記を出すときは M2M を1回だけ回す（_translate_loop のメモ）。
        """
        eng, src, tgt = plan
        route = {"lang": tgt, "order": order, "sig": plan,
                 "share": None, "base": None, "post": None}
        if eng == "fugumt":
            from translate import (translate as _tr,
                                   load_translator, loaded_precision)
            import translate as _tmod
            if loaded_precision() not in (None, aux_prec):
                _tmod.unload("fugumt")   # 精度切替は先に解放してから
            load_translator(precision=aux_prec)
            route["fn"] = _tr
        elif eng == "opencc":
            from translate import convert_zh_variant
            # 初回変換をここで行い、依存ファイル不足を字幕開始前に検出する。
            convert_zh_variant("测试", tgt)
            route["fn"] = lambda t, _t=tgt: convert_zh_variant(t, _t)
        else:
            from translate import (translate_m2m, load_translator_zh,
                                   convert_zh_variant)
            load_translator_zh()
            route["fn"] = lambda t, _s=src, _t=tgt: translate_m2m(t, _s, _t)
            if tgt in ("zh", "zh_tw", "zh_hk"):
                if tgt != "zh":
                    convert_zh_variant("测试", tgt)   # OpenCC の依存不足を先に検出
                route["share"] = ("m2m", src, "zh")
                route["base"] = lambda t, _s=src: translate_m2m(t, _s, "zh")
                route["post"] = lambda z, _t=tgt: convert_zh_variant(z, _t)
        return route

    def _set_routes(self, routes, sig):
        """経路一式を差し替える。主言語の経路は従来名 _translate / _translate_sig にも置く"""
        self._routes = routes
        self._routes_sig = sig
        head = routes[0] if routes else None
        self._translate = head["fn"] if head else None
        self._translate_sig = head["sig"] if head else None

    def translate_routes(self):
        """有効な翻訳先 [(言語, 表示順)]（表示順で並ぶ・先頭が主言語）"""
        return [(r["lang"], r["order"]) for r in self._active_routes()]

    def _active_routes(self):
        """翻訳ワーカーが回す経路。_routes が無く _translate だけ置かれている
        （単一経路を直接差し込むテスト・旧来の呼び出し）場合はそれを1本として扱う"""
        if self._routes:
            return self._routes
        if self._translate is None:
            return []
        sig = self._translate_sig or ("", "", "")
        return [{"lang": sig[2], "order": 0, "sig": sig, "fn": self._translate,
                 "share": None, "base": None, "post": None}]

    def _expected_download_mb(self, cfg):
        """この設定で未キャッシュのモデルの合計DLサイズ(MB)と、DLが要るかを返す"""
        total = 0
        import asr_model
        model_id = cfg.get("asr_model", "k2-ja")
        caps = asr_model.MODELS.get(model_id, asr_model.MODELS["k2-ja"])["caps"]
        if model_id == "sensevoice":
            if not asr_model.cached("sensevoice"):
                total += _MODEL_SIZES_MB["asr_sv"]
        elif not os.path.isdir(os.path.join(
                _hub_dir(), "models--reazon-research--reazonspeech-k2-v2")):
            total += _MODEL_SIZES_MB["asr"]
        # 句読点内蔵モデル（SenseVoice等）ではBERTを使わないためDLも不要
        if cfg.get("punctuate", True) and not caps["punct"]:
            import punct
            prec = _aux_precision(cfg)
            if not punct.cached(prec):
                total += _MODEL_SIZES_MB[
                    "punct" if prec == "fp32" else "punct_int8"]
        if cfg.get("sound_fx", False):
            import soundfx
            if not soundfx.cached():
                total += _MODEL_SIZES_MB["soundfx"]
        engines = {plan[0] for _, _, plan in self._translate_plans(cfg)}
        if engines:
            import translate
            if "m2m" in engines and not translate.cached_zh():
                total += _MODEL_SIZES_MB["translate_zh"]
            if "fugumt" in engines and not translate.cached():
                total += _MODEL_SIZES_MB["translate"]
        return total, total > 0

    def _dl_monitor(self, total_mb, stop_evt):
        """DL中の models/ の増加量を監視し、進捗をGUIへ流す（別スレッド）"""
        hub = _hub_dir()
        start = _dir_size_mb(hub)
        while not stop_evt.wait(0.5):
            done = max(0.0, _dir_size_mb(hub) - start)
            pct = min(99, int(done / total_mb * 100)) if total_mb > 0 else 0
            self.on_state("loading",
                          f"初回のみ: モデルをダウンロード中... "
                          f"{done:.0f} / 約{total_mb:.0f}MB ({pct}%)")

    def _load(self, cfg):
        """設定に応じてモデル群をロード（変更が無ければ再利用）"""
        self._load_warn = ""    # このロードでの非致命的な警告（英訳/句読点の失敗など）
        # ホットワードは共通＋使用中プロファイルの合成（内容が変わればASRを再ロード）
        hw_entries = self._hotword_entries(cfg)
        self._hw_baked = tuple(hw_entries)
        sig =(cfg.get("precision", "int8-fp32"), tuple(hw_entries),
               cfg.get("hotwords_score", 2.0),
               cfg.get("asr_model", "k2-ja"), cfg.get("asr_lang", "auto"))

        # 各モデルの「ロードが要るか」を個別判定（ASRの再利用判定に引きずられない）。
        # 一度ロードしたモデルは保持し、ON/OFFの実効切替は _run 側が cfg で行う。
        from asr_model import MODELS
        model_id = cfg.get("asr_model", "k2-ja")
        model_caps = MODELS.get(model_id, MODELS["k2-ja"])["caps"]
        reload_asr = self._model is None or sig != self._model_sig
        # 句読点内蔵モデル（SenseVoice等）ではBERTを使わない。ロードを省き、
        # モデル切替で不要になった常駐BERTはここで解放する（メモリ返却）
        if model_caps["punct"] and self._punct is not None:
            import punct
            punct.unload()
            self._punct = None
        aux_prec = _aux_precision(cfg)
        need_punct = cfg.get("punctuate", True) and not model_caps["punct"]
        if need_punct and self._punct is not None:
            import punct
            # 常駐中と同じ精度ならそのまま使う（高精度モードの切替時だけ積み直し）
            need_punct = punct.loaded_precision() != aux_prec
        # 音イベント検出（笑い・拍手等）はASRと独立した付加機能。
        # OFFに切り替えたら分類器を解放する（約115MB返却）
        if not cfg.get("sound_fx", False):
            self._sfx_tagger = None
        need_sfx = cfg.get("sound_fx", False) and self._sfx_tagger is None
        plans = self._translate_plans(cfg)
        # FuguMT(英訳)だけは精度が切り替わるので sig に含める。M2M系は変換時点で
        # int8 のため、高精度モードを切り替えても積み直す必要がない
        rsig = tuple((order, tgt, _translate_signature(plan, aux_prec))
                     for order, tgt, plan in plans)
        need_trans = bool(plans) and self._routes_sig != rsig
        if cfg.get("translate", False):
            n_targets = len(translate_targets(cfg))
            if not plans:
                # 認識言語と翻訳先が同じ（例: 中国語認識＋中国語訳）→ 翻訳は無意味
                self._set_routes([], None)
                self._load_warn = "認識言語と翻訳先が同じため、翻訳はスキップされます"
            elif len(plans) < n_targets:
                self._load_warn = "認識言語と同じ翻訳先は省いて翻訳します"
        if not (reload_asr or need_punct or need_trans or need_sfx):
            return  # ロード対象なし（設定のON/OFFは次の _run で即反映）

        # 軽量版はモデルが無ければ初回だけ自動DLされる。その進捗をGUIへ流す。
        total_mb, need_dl = self._expected_download_mb(cfg)
        stop_evt = threading.Event()
        mon = None
        if need_dl:
            self.on_state("loading",
                          f"初回のみ: モデルをダウンロード中... (約{total_mb:.0f}MB)")
            mon = threading.Thread(target=self._dl_monitor,
                                   args=(total_mb, stop_evt), daemon=True)
            mon.start()

        try:
            if reload_asr:
                self.on_state("loading", "認識モデルをロード中...")
                from asr_model import load_by_config
                hw_path = ""
                if hw_entries:
                    from vocab import write_hotwords
                    # 認識誘導（hotwords_file）は transducer系（k2）のみ対応。
                    # 表記置換は _run が _build_words で作る（動作中の差し替えと共通）
                    if model_caps["hotwords"]:
                        # 固定パスに書き出す（mkstempだと毎回%TEMP%に溜まるため）
                        hw_path = write_hotwords(
                            hw_entries, wordstore.data_path("_hotwords_gen.txt"))
                self._model, self._asr_caps = load_by_config(
                    model_id, hotwords_file=hw_path,
                    hotwords_score=cfg.get("hotwords_score", 2.0),
                    precision=cfg.get("precision", "int8-fp32"),
                    language=cfg.get("asr_lang", "auto"))
                self._model_sig = sig

            # 句読点・英訳は「付加機能」。ロードに失敗しても ASR（本体）は落とさず、
            # その機能だけ無効にして続行する（＝日本語字幕は出続ける）。
            if need_punct:
                self.on_state("loading", "句読点モデルをロード中...")
                try:
                    import punct
                    warn = self._load_punct(punct, aux_prec)
                    self._punct = punct.add_punctuation
                    if warn:
                        self._load_warn = warn
                        self._log_load_error("句読点モデル（int8が壊れたため fp32 へ）")
                except Exception as e:
                    self._punct = None
                    # fp32 でも自己診断に落ちた（int8 の飽和とは別の原因）。
                    # punct を try の中で import しているため except 節では
                    # 例外クラスを直接参照できず、型名で見分ける
                    if type(e).__name__ == "SelfTestFailed":
                        self._load_warn = "句読点モデルがこのPCでは正しく動きません"
                        self._log_load_error("句読点モデル（自己診断に失敗）")
                    else:
                        self._load_warn = "句読点の読み込みに失敗"
                        self._log_load_error("句読点モデル")

            if need_sfx:
                self.on_state("loading", "音イベント検出モデルをロード中...")
                try:
                    import soundfx
                    self._sfx_tagger = soundfx.load_tagger()
                except Exception:
                    self._sfx_tagger = None
                    self._load_warn = "音イベント検出の読み込みに失敗（演出なしで続行）"
                    self._log_load_error("音イベント検出モデル")

            if need_trans:
                routes, failed = [], []
                for order, tgt, plan in plans:
                    label = _TRANS_LABEL.get(tgt, f"{tgt}訳")
                    self.on_state("loading", f"翻訳モデル({label})をロード中...")
                    try:
                        routes.append(self._load_route(order, tgt, plan, aux_prec))
                    except Exception:
                        failed.append(label)
                        self._log_load_error(f"翻訳モデル({label})")
                # 主言語が読めなかったら、残った先頭を主言語に繰り上げる
                # （翻訳のみ表示で本文になる言語が無いと字幕が空になるため）
                if routes and routes[0]["order"] != 0:
                    routes[0]["order"] = 0
                self._set_routes(routes, rsig if not failed else None)
                if failed:
                    self._load_warn = ("・".join(failed)
                                       + "の読み込みに失敗（"
                                       + ("翻訳なしで続行" if not routes
                                          else "その言語を省いて続行") + "）")
                # 切替で使わなくなった側の翻訳バックエンドを解放（メモリ返却）。
                # 複数言語では FuguMT と M2M を同時に使うことがあるので、どの経路も
                # 使っていない側だけを解放する
                from translate import unload as unload_translator
                used = {r["sig"][0] for r in routes}
                for eng in ("fugumt", "m2m"):
                    if eng not in used:
                        unload_translator(eng)
        finally:
            stop_evt.set()
            if mon is not None:
                mon.join(timeout=2)

    def _build_vad(self, min_silence_ms, min_speech_ms=None):
        import sherpa_onnx
        c = sherpa_onnx.VadModelConfig()
        c.silero_vad.model = VAD_MODEL_PATH
        c.silero_vad.threshold = 0.5
        c.silero_vad.min_silence_duration = min_silence_ms / 1000.0
        c.silero_vad.min_speech_duration = (
            min_speech_ms / 1000.0 if min_speech_ms in (250, 150, 100, 75, 50)
            else VAD_MIN_SPEECH_SEC)
        c.silero_vad.window_size = WINDOW_SIZE
        c.sample_rate = SAMPLE_RATE
        return sherpa_onnx.VoiceActivityDetector(c, buffer_size_in_seconds=30)

    # 上流 reazonspeech.k2.asr.transcribe と同じ無音パディング（k2の認識精度に効く）。
    # ラッパー2関数のためだけに librosa→sklearn/scipy 系が配布物に入っていたため、
    # 実体（パディング＋sherpa_onnxデコード）をここへインライン化した。
    # SenseVoice には入れない（caps["pad"]=False）。入れると感情ラベルが潰れ、
    # かつトークン間へ余分な空白が入るため、素の発話をそのまま食わせる。
    PAD_SECONDS = 0.9

    def _recognize(self, samples):
        # 単一Recognizerを2話者で共有するため decode を直列化（交互会話ならほぼ待ち無し）
        with self._rec_lock:
            if self._asr_caps.get("pad", True):
                samples = np.pad(samples, int(self.PAD_SECONDS * SAMPLE_RATE))
            stream = self._model.create_stream()
            stream.accept_waveform(SAMPLE_RATE, samples)
            self._model.decode_stream(stream)
            return stream.result.text.strip()

    def _next_fid(self):
        with self._fid_lock:
            self._fid += 1
            return self._fid

    def translating(self) -> bool:
        """翻訳ワーカーが実際に有効か。

        設定の translate=True でも、再起動待ち・翻訳モデルのロード失敗・
        原文=翻訳先ではワーカーは動かない。翻訳のみ表示（displayMode="en"）の
        併記フォールバック判定は cfg ではなくこちらを使う。
        """
        return bool(self._translate_on)

    # ---------------- 開始 / 停止 ----------------

    @property
    def lifecycle_state(self):
        """内部ライフサイクル状態（stopped/starting/running/stopping/error）。"""
        with self._state_lock:
            return self._lifecycle_state

    def _set_lifecycle(self, state):
        with self._state_lock:
            self._lifecycle_state = state
            self.running = state == "running"

    def _finish_session(self, state, detail):
        """セッションの最終状態を確定してGUIへ通知する。"""
        # 稼働中の警告は停止と同時に意味を失う。残すとコックピットに
        # 前回の警告が出たままになるので、ここで必ず解除する。
        if self._twarned:
            self._twarned = False
            self.on_warn("translate", "", False)
        self.on_warn("audio", "", False)
        self._set_lifecycle(state)
        self.on_state(state, detail)

    def _run_after_start_notice(self, cfg, gate):
        """start() の状態通知が完了してからセッション本体を動かす。"""
        gate.wait()
        self._run(cfg)

    def start(self, cfg: dict):
        """認識を開始する（別スレッド）。

        開始済み・ロード中・停止処理中の要求は安全なno-opとして False を返す。
        """
        with self._state_lock:
            thread = self._thread
            if thread is not None and thread.is_alive():
                return False
            if self._lifecycle_state in ("starting", "running", "stopping"):
                return False

            self._stop.clear()
            self._lifecycle_state = "starting"
            self.running = False
            gate = threading.Event()
            self._session_cfg = dict(cfg)
            thread = threading.Thread(
                target=self._run_after_start_notice,
                args=(self._session_cfg, gate), daemon=True,
                name="CaptionEngine",
            )
            self._thread = thread

            try:
                # 先にスレッドを生存状態にすることで、同時に来た stop() が
                # 「まだスレッド無し」と誤認して次の start() を許す隙間をなくす。
                thread.start()
            except Exception:
                gate.set()
                if self._thread is thread:
                    self._thread = None
                self._lifecycle_state = "error"
                self.running = False
                self.on_state("error", "認識処理を開始できませんでした")
                raise

            try:
                self.on_state("loading", "起動準備中...")
            finally:
                gate.set()
        return True

    def stop(self, timeout=5):
        """停止を要求する。

        timeout 内にモデルロード等が終わらなくてもスレッド参照を捨てない。
        生きている旧セッションが終了するまでは start() が次を起動できないため、
        ロードの二重化を防げる。停止完了なら True、処理継続中なら False。
        """
        with self._state_lock:
            thread = self._thread
            if thread is None or not thread.is_alive():
                self._thread = None
                already_stopped = self._lifecycle_state == "stopped"
                self._lifecycle_state = "stopped"
                self.running = False
                self._stop.set()
                notify_stopped = not already_stopped
            else:
                notify_stopped = False
                notify = self._lifecycle_state != "stopping"
                self._lifecycle_state = "stopping"
                self.running = False
                self._stop.set()

        if notify_stopped:
            self.on_state("stopped", "停止しました")
        if thread is None or not thread.is_alive():
            return True

        if notify:
            self.on_state("stopping", "停止処理中...")

        # コールバックから stop() された場合に自分自身を join しない。
        if thread is threading.current_thread():
            return False
        thread.join(timeout=max(0, timeout))
        return not thread.is_alive()

    def _apply_glossary(self, text, sig):
        """英訳辞書: 翻訳前に日本語側で英訳語へ置換（固有名詞の訳を固定）。

        ラテン文字は NMT を素通りするか行き先の言語へ音写されるので、英訳
        以外でも効く（実測 2026-08-23: おるか→Oruka→오루카／奥鲁卡。置換
        無しだと固有名詞が消え、空いた穴を埋めて別の話に化けていた）。
        対象は原文が日本語の経路だけ。辞書が「日本語表記→英訳」なので、
        中国語認識（src=zh）では引きようがない（opencc もこれで外れる）。
        """
        gloss = self._gloss   # 単語セットの切替で差し替わるので1回だけ読む
        if not (gloss and sig[0] in ("fugumt", "m2m") and sig[1] == "ja"):
            return text
        # 英訳では辞書を全部使う。多言語訳では固有名詞だけに絞る
        # （英訳が大文字で始まるものを固有名詞とみなす）。「配信→stream」
        # のような一般語まで英字にすると、元は正しく訳せていた語が壊れる
        # （実測 2026-08-23: zh は「配信→直播」が「流」に化けた。ko は
        # 逆に「배달＝配達」が「스트림」へ直ったが、副作用の方が大きい）。
        proper_only = sig[0] != "fugumt"
        for ja, en_word in gloss:
            if proper_only and not en_word[:1].isupper():
                continue
            if ja in text:
                text = text.replace(ja, en_word)
        return text

    def _translate_loop(self):
        """確定行を翻訳先ごとに訳す（認識ループとは別スレッド）。

        1行ぶんの全言語を順に回し、訳せた言語から1つずつ通知する（遅い言語を
        待たずに速い言語を先に出す）。順番は _exec_order（主言語が先頭）。
        """
        q = self._tq
        while True:
            item = q.get()
            if item is None:      # 停止サインで終了
                break
            fid, src = item
            memo = {}             # 中国語の表記違いで M2M の訳を共有する
            all_ok = True
            for r in _exec_order(self._active_routes()):
                text = self._apply_glossary(src, r["sig"] or ("", "", ""))
                try:
                    if r.get("share"):
                        key = (r["share"], text)
                        if key not in memo:
                            memo[key] = r["base"](text)
                        out = r["post"](memo[key]) if memo[key] else ""
                    else:
                        out = r["fn"](text)
                except Exception:
                    out = ""
                    self._log_translate_error(text)
                if not self._translate_on:
                    break
                # 訳が出せなかった行も必ず通知する。翻訳のみ表示には「字幕本体」が
                # 無いため、ここで黙ると画面が空になる（訳が来ない行は表示されない）。
                # 原文を fallback として渡し、表示側で日本語へ切り替えさせる。
                self.on_translation(fid, out or src, not out,
                                    lang=r["lang"], order=r["order"])
                all_ok = all_ok and bool(out)
            if self._translate_on:
                self._note_translate_result(all_ok)

    def _emit_fallback(self, fid, text):
        """訳さない／訳せなくなった行を、全翻訳先へ原文（fallback）として通知する。
        経路がまだ無くても1回は通知する（翻訳のみ表示で行が消えないように）"""
        routes = self._active_routes() or [{"lang": "", "order": 0}]
        for r in routes:
            self.on_translation(fid, text, True, lang=r["lang"], order=r["order"])

    def _emit_final_translation(self, fid, text, masked):
        """確定行の訳を用意する。伏せ字を含む行は訳さず原文へ倒す。

        翻訳モデルは伏せ字（`○`）を未知の記号として扱い、文脈から適当な語で
        埋めてしまう。伏せたい語が別の語に化けて、利用者の意図が破られる:

            この○○○が本当にひどいと思う
              en: Think this is really terrible      ← ○○○ が消える
              zh: 这个2010年,我觉得真的很糟糕。       ← 「2010年」に化ける
              ko: 10년이 넘어서서 웃었다.             ← 「10年」に化ける

        訳させない代わりに、**黙ってはいけない**。翻訳のみ表示には「字幕本体」が
        無いため、通知しないとその行だけ画面が空になる（_translate_loop の同じ
        注記を参照）。原文＝伏せ字済みの日本語を fallback として渡す。

        _note_translate_result は呼ばない。これは翻訳の失敗ではないので、
        伏せ字が続いたときに「英訳が連続失敗」の警告を出させない。
        """
        if masked:
            self._emit_fallback(fid, text)
        else:
            self._queue_translation(fid, text)

    def _queue_translation(self, fid, text):
        """確定行を翻訳キューへ積む。混雑で押し出された行は原文へ落とす。

        間引かれた行には訳が永遠に来ない。翻訳のみ表示ではそれがそのまま
        「字幕が消えた」になるため、捨てた行をここで原文として通知する。
        """
        for dfid, dtext in _offer_bounded_latest(
                self._tq, (fid, text), TRANSLATION_QUEUE_RECOVER_ITEMS):
            self.perf["translate_dropped"] += 1
            self._emit_fallback(dfid, dtext)

    def _note_translate_result(self, ok):
        """英訳の連続失敗を数え、しきい値で警告を出す／回復で解除する。

        1行の失敗は元々ありうる（記号だけの断片など）。配信中に問題なのは
        「ずっと出ていない」状態なので、連続本数で判定する。
        """
        if ok:
            if self._twarned:
                self._twarned = False
                self.on_warn("translate", "", False)
            self._tfail = 0
            return
        self._tfail += 1
        self.perf["translate_fail"] += 1
        if self._tfail >= TRANSLATE_FAIL_WARN and not self._twarned:
            self._twarned = True
            self.on_warn(
                "translate",
                f"英訳が{self._tfail}行連続で失敗しています"
                "（翻訳のみ表示では原文を表示中）。停止→開始で復帰することがあります",
                True)

    def _log_translate_error(self, text):
        """英訳ワーカーで起きた例外を translate_error.log に残す（無言失敗の可視化）"""
        try:
            import traceback
            with open(os.path.join(DATA_BASE, "translate_error.log"),
                      "a", encoding="utf-8") as f:
                f.write(f"--- 英訳失敗: {text!r}\n")
                f.write(traceback.format_exc() + "\n")
        except OSError:
            pass

    def _stop_translate_worker(self):
        # セッション終了後に古い翻訳を延々と消化すると、次回開始時のworkerと
        # 重なり得る。未処理分は捨て、現在処理中の1件だけ完了を待って終了する。
        self._translate_on = False
        q = self._tq
        worker = self._tworker
        if q is not None:
            while True:
                try:
                    q.get_nowait()
                except queue.Empty:
                    break
            q.put_nowait(None)
        if (worker is not None and worker.is_alive()
                and worker is not threading.current_thread()):
            worker.join()
        if self._tworker is worker:
            self._tworker = None
        if self._tq is q:
            self._tq = None

    def _resolve_sources(self, cfg):
        """入力ソースを決める。 [(device, speaker, is_primary), ...]
        通常は1本（話者ラベル空＝従来どおり）。1対1コラボ時のみ2本目（相手）を足す。
        相手のソースは2方式: 入力デバイス（仮想ケーブル） or
        ("process", exe名) のプロセスループバック（方式2・仮想ケーブル不要）。
        コラボ未対応OS（mac）では collab 設定を無視して通常の1本にする（多重ガード）。"""
        dev = cfg.get("device", None)
        if cfg.get("collab") and platform_compat.collab_supported():
            guest_src = None
            if cfg.get("collab_source", "process") == "process":
                pname = (cfg.get("collab_process") or "").strip()
                if pname:
                    guest_src = ("process", pname)
            if guest_src is None:      # デバイス方式 or プロセス未指定のフォールバック
                cdev = cfg.get("collab_device", None)
                if cdev not in (None, "", "default"):
                    guest_src = cdev
            if guest_src is not None:
                self_name = (cfg.get("self_name") or "自分").strip() or "自分"
                guest_name = (cfg.get("guest_name") or "ゲスト").strip() or "ゲスト"
                return [(dev, self_name, True), (guest_src, guest_name, False)]
        return [(dev, "", True)]

    def _stream_loop(self, cfg, device, speaker, is_primary):
        """1入力ソースの取り込み→VAD→認識ループ（話者ラベル付き）。ソースごとに1スレッド。
        認識は共有Recognizerを _recognize 内のロックで直列化する。"""
        try:
            import sounddevice as sd
            vad = self._build_vad(cfg.get("silence_ms", 300),
                                  cfg.get("min_speech_ms"))
            audio_q: "queue.Queue[np.ndarray]" = queue.Queue(
                maxsize=AUDIO_QUEUE_MAX_BLOCKS)
            last_level_t = [0.0]
            # 「開いているのに音が来ない」を測るための最終受信時刻。
            # コールバックが止まっても queue.Empty が続くだけで例外にならず、
            # 状態は running のままになるため、ここを唯一の生存信号にする。
            last_audio_t = [time.time()]
            stalled = [False]
            # 音イベント検出（笑い・拍手等）。VADとは独立に同じ音声を見る
            # （笑い声は「発話」と見なされず、VAD経由ではASRに届かないため）。
            # 検出器はソースごと・分類器は全ソース共有（soundfx側で直列化）
            sfx = None
            if self._sfx_tagger is not None:
                from soundfx import SoundFxDetector
                sfx = SoundFxDetector(self._sfx_tagger,
                                      self.on_sound_event, speaker)

            def handle_mono(mono):
                mono = np.asarray(mono, dtype=np.float32).reshape(-1)
                last_audio_t[0] = time.time()
                # ループバックは可変長で届くため、micと同じ512sample単位へ
                # 揃えて「約30秒」の上限が入力方式に左右されないようにする。
                for offset in range(0, len(mono), WINDOW_SIZE):
                    chunk = np.array(
                        mono[offset:offset + WINDOW_SIZE],
                        dtype=np.float32, copy=True)
                    dropped = _offer_bounded_latest(
                        audio_q, chunk, AUDIO_QUEUE_RECOVER_BLOCKS)
                    if dropped:   # 認識が追いつかず捨てた音声＝字幕の歯抜け
                        self.perf["audio_dropped"] += len(dropped)
                if is_primary:   # レベルメーターは主入力（自分のマイク）だけ流す
                    now = time.time()
                    if len(mono) and now - last_level_t[0] >= 0.1:
                        last_level_t[0] = now
                        rms = float(np.sqrt(np.mean(mono ** 2)))
                        self.on_level(min(1.0, rms * 8), speaker)

            def callback(indata, frames, time_info, status):
                # status を捨てると取りこぼしがどこにも残らない。字幕が
                # 歯抜けになったとき原因を切り分けられるよう数だけ持つ。
                if status and getattr(status, "input_overflow", False):
                    self.perf["audio_overflow"] += 1
                handle_mono(indata[:, 0].copy())

            interval_samples = int(cfg.get("interval", 0.4) * SAMPLE_RATE)
            max_samples = int(cfg.get("max_utt", 12.0) * SAMPLE_RATE)

            # 入力ストリームを開く: ("process", exe名) → プロセスループバック（方式2）
            #                       それ以外 → 通常の入力デバイス
            def open_stream():
                if isinstance(device, tuple) and device[0] == "process":
                    from proc_loopback import ProcessLoopbackCapture
                    return ProcessLoopbackCapture(device[1],
                                                  on_audio=handle_mono)
                dev = None if device in ("", "default") else device
                return sd.InputStream(samplerate=SAMPLE_RATE, channels=1,
                                      dtype="float32", blocksize=WINDOW_SIZE,
                                      device=dev, callback=callback)

            def close_stream(st):
                if st is None:
                    return
                try:
                    st.__exit__(None, None, None)
                except Exception:
                    pass          # 既に死んでいるデバイスの後始末は結果を問わない

            # 初回のオープン失敗は従来どおり致命的（デバイス指定ミス等は
            # 黙って再試行するより止めて伝えたほうがよい）。開き直しの対象は
            # 「一度は開けたのに途中で音が来なくなった」ケースだけ。
            stream = open_stream()
            stream.__enter__()

            buffer = np.empty(0, dtype=np.float32)
            last_partial_len = 0
            partial_gap = interval_samples   # 次の途中経過までに要る新規音声量（適応）

            try:
                while not self._stop.is_set():
                    if stream is None:        # 無言死からの復帰を試みる
                        try:
                            stream = open_stream()
                            stream.__enter__()
                            last_audio_t[0] = time.time()
                        except Exception:
                            close_stream(stream)  # 開けたが開始に失敗した分
                            stream = None
                            self._stop.wait(AUDIO_STALL_RETRY_SEC)
                            continue
                    err = getattr(stream, "error", None)
                    if err:                      # ループバック側の実行時エラー
                        raise RuntimeError(err)
                    try:
                        block = audio_q.get(timeout=0.2)
                    except queue.Empty:
                        # 入力の無言死: ストリームは開いたままなのにコールバックが
                        # 来なくなる（デバイスの抜き差し・既定デバイスの切替・
                        # 排他モードの奪取など）。例外にならないので状態は
                        # 「認識中」のまま字幕だけが止まる。気づけるように警告し、
                        # 開き直して自力復帰を試みる。
                        if time.time() - last_audio_t[0] > AUDIO_STALL_SEC:
                            if not stalled[0]:
                                stalled[0] = True
                                self.on_warn(
                                    "audio",
                                    "音声が届いていません（入力デバイスを確認して"
                                    "ください）。自動で開き直しています", True)
                            close_stream(stream)
                            stream = None
                            self._stop.wait(AUDIO_STALL_RETRY_SEC)
                        continue
                    if stalled[0]:               # 音が戻った
                        stalled[0] = False
                        self.on_warn("audio", "", False)
                    buffer = np.concatenate([buffer, block])
                    while len(buffer) >= WINDOW_SIZE:
                        chunk = buffer[:WINDOW_SIZE]
                        vad.accept_waveform(chunk)
                        if sfx is not None:
                            sfx.feed(chunk)
                        buffer = buffer[WINDOW_SIZE:]

                    # 確定した発話
                    while not vad.empty():
                        samples = np.array(vad.front.samples, dtype=np.float32)
                        vad.pop()
                        t0 = time.time()
                        text = self._recognize(samples)
                        self.perf["final_n"] += 1
                        self.perf["final_ms"] += (time.time() - t0) * 1000
                        masked = False
                        if text:
                            if self._asr_caps.get("spaces"):
                                from asr_model import strip_cjk_spaces
                                text = strip_cjk_spaces(text)
                            # 単語セットの切替で差し替わるので1回だけ読む
                            replacer = self._replacer
                            if replacer is not None:
                                text = replacer(text)
                            # SenseVoice系は句読点を内蔵しているため後段のBERTは
                            # スキップ（日本語以外にBERTは使えない）。数字は
                            # アラビア数字で出ないので numnorm は通す。
                            if (cfg.get("num_arabic", True)
                                    and not self._asr_caps.get("itn")):
                                text = normalize_numbers(text)   # 三十五 → 35
                            if (self._punct is not None
                                    and cfg.get("punctuate", True)
                                    and not self._asr_caps.get("punct")):
                                text = self._punct(text)
                            mask = self._mask   # 切替で差し替わるので1回だけ読む
                            if mask is not None:      # 禁止ワードを伏せ字化
                                m = mask(text)
                                masked = m != text
                                text = m
                        if text:
                            fid = self._next_fid()
                            self.on_final(text, fid, speaker)
                            self._log_final(text, speaker)
                            if self._translate_on:
                                self._emit_final_translation(fid, text, masked)
                        else:
                            # 後処理で空になった発話は出さず、薄文字だけ消す
                            self.on_partial("", speaker)
                        last_partial_len = 0
                        partial_gap = interval_samples   # 新しい発話は素早く出す

                    # 発話中の途中経過（「確定した字幕だけ表示」がONなら作らない。
                    # 表示を止めるだけでなく末尾デコードごと省くのでCPUも軽くなる。
                    # 最長時間での強制確定は下の flush で従来どおり効く）
                    if vad.is_speech_detected():
                        cur = np.array(vad.current_segment.samples,
                                       dtype=np.float32)
                        if _should_emit_partial(cfg, len(cur),
                                                last_partial_len, partial_gap):
                            last_partial_len = len(cur)
                            # 薄文字は末尾だけデコード（長発話でも1回のコストを一定に。
                            # 確定字幕は従来どおり発話全体をデコードするので精度不変）
                            win = int(PARTIAL_WINDOW_SEC * SAMPLE_RATE)
                            tail = cur[-win:] if len(cur) > win else cur
                            t0 = time.time()
                            p = self._recognize(tail)
                            dt = time.time() - t0
                            self.perf["partial_n"] += 1
                            self.perf["partial_ms"] += dt * 1000
                            # 適応スロットリング: デコードが interval に収まらない
                            # 遅いCPUでも張り付かないよう、所要時間×2 ぶんの新規音声が
                            # 貯まるまで次の途中経過を待つ（＝途中経過デコードの占有率を
                            # 最大50%に制限。速いCPUでは gap=interval のまま挙動不変）
                            partial_gap = max(interval_samples,
                                              int(dt * 2.0 * SAMPLE_RATE))
                            if self._asr_caps.get("spaces"):
                                from asr_model import strip_cjk_spaces
                                p = strip_cjk_spaces(p)
                            if (cfg.get("num_arabic", True)
                                    and not self._asr_caps.get("itn")):
                                p = normalize_numbers(p)
                            mask = self._mask
                            if mask is not None:      # 認識中(薄文字)も伏せ字化
                                p = mask(p)
                            if len(cur) > win and p:
                                p = "…" + p   # 冒頭が省略されていることを示す
                            self.on_partial(p, speaker)
                        if len(cur) >= max_samples:
                            vad.flush()
            finally:
                close_stream(stream)
        except Exception as e:
            # このソースで致命的エラー → 全体を止めて _run 側で通知
            self._stream_error = f"実行エラー（{speaker or '入力'}）: {e}"
            self._stop.set()

    def _run(self, cfg):
        try:
            try:
                self._load(cfg)
            except Exception as e:  # モデル・単語帳のエラーをGUIへ
                if self._stop.is_set():
                    self._finish_session("stopped", "停止しました")
                    return
                info = (type(e).__name__ + " " + str(e)).lower()
                netish = any(k in info for k in (
                    "connection", "download", "resolve", "timeout", "network",
                    "getaddrinfo", "maxretry", "httperror", "localentrynotfound",
                    "offline", "temporarily", "ssl"))
                if netish:
                    detail = ("モデルのダウンロードに失敗しました。"
                              "ネット接続を確認して、もう一度 ▶開始 してください"
                              "（ダウンロード済みの分は続きから取得します）")
                else:
                    detail = f"ロード失敗: {e}"
                self._finish_session("error", detail)
                return

            # ロードはライブラリ内部でブロックすることがあり、途中停止を即時には
            # 中断できない。完了直後に停止要求を確認し、音声入力は開始しない。
            if self._stop.is_set():
                self._finish_session("stopped", "停止しました")
                return

            # 英訳ワーカー起動（この設定で有効なときだけ）。確定行を別スレッドで翻訳し認識を止めない
            self._translate_on = cfg.get("translate", False) and self._translate is not None
            self._tq = queue.Queue(maxsize=TRANSLATION_QUEUE_MAX_ITEMS)
            self._tworker = None
            if self._translate_on:
                self._tworker = threading.Thread(target=self._translate_loop,
                                                 daemon=True)
                self._tworker.start()

            self._open_log(cfg)             # 文字起こしログをこのセッション用に開く
            # 禁止ワードの伏せ字化・英訳辞書（固有名詞の訳を固定）・表記置換を用意。
            # ロード中に単語セットが切り替わっていれば cfg は新しいセット名になっている
            with self._words_lock:
                self._build_words(cfg)
            self._stream_error = None
            self.perf = self._fresh_perf()   # セッションごとに計測をリセット
            self._tfail = 0
            self._twarned = False

            if self._stop.is_set():
                self._stop_translate_worker()
                self._close_log()
                self._finish_session("stopped", "停止しました")
                return

            # 入力ソース（通常=1本 / 1対1コラボ=2本）ごとにスレッドを起こす
            sources = self._resolve_sources(cfg)
            threads = [threading.Thread(target=self._stream_loop,
                                        args=(cfg, dev, spk, prim), daemon=True)
                       for dev, spk, prim in sources]
            for t in threads:
                t.start()
            # スレッドが1本でも走り出すまで少し待ち、致命的エラーが無ければ「認識中」に
            self._stop.wait(0.3)
            if self._stream_error:
                self._stop_translate_worker()
                self._close_log()
                self._finish_session("error", self._stream_error)
                return
            if not self._stop.is_set():
                self._set_lifecycle("running")
                self.on_state(
                    "running",
                    "認識中" + (f"  ※{self._load_warn}" if self._load_warn else ""),
                )

            # 停止指示、または全ソースが（エラー等で）終了するまで待つ
            while not self._stop.is_set() and any(t.is_alive() for t in threads):
                self._stop.wait(0.2)
            for t in threads:
                t.join(timeout=5)

            self._stop_translate_worker()
            self._close_log()
            self.on_level(0.0, "")
            self.on_partial("", "")
            if self._stream_error:
                self._finish_session("error", self._stream_error)
            else:
                self._finish_session("stopped", "停止しました")
        except Exception as e:
            # 音声入力準備など、ロード後の予期しない失敗でも状態を宙ぶらりんにしない。
            self._stop_translate_worker()
            self._close_log()
            if self._stop.is_set():
                self._finish_session("stopped", "停止しました")
            else:
                self._finish_session("error", f"起動失敗: {e}")
        finally:
            with self._state_lock:
                if self._thread is threading.current_thread():
                    self._thread = None


def list_input_devices():
    """入力デバイス一覧を [{index, name, default}] で返す

    Windowsでは同じマイクがMME/DirectSound/WASAPI等で重複して並ぶため、
    既定入力デバイスと同じホストAPIのものに絞って返す。
    """
    import sounddevice as sd
    out = []
    try:
        default_idx = sd.default.device[0]
        default_api = sd.query_devices(default_idx)["hostapi"] \
            if default_idx is not None and default_idx >= 0 else None
    except Exception:
        default_idx, default_api = -1, None
    for i, d in enumerate(sd.query_devices()):
        if d.get("max_input_channels", 0) <= 0:
            continue
        if default_api is not None and d.get("hostapi") != default_api:
            continue
        out.append({"index": i, "name": d["name"],
                    "default": i == default_idx})
    return out
