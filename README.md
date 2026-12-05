# Mojicast

**配信用リアルタイム字幕アプリ — 音声認識・句読点付け・翻訳まで、すべてローカルで。**

_A free, fully offline real-time captioning app for live streamers: Japanese speech recognition, punctuation, and translation into up to 3 languages at once — all running locally on your PC. Works with OBS, YouTube Live, Twitch and TikTok LIVE Studio._

日本語の話し声をリアルタイムに字幕化し、OBS のブラウザソースに重ねられます。音声はネットに送られず、
モデルの推論も含めてすべてお使いの PC の中だけで動きます。

🌐 **製品ページ: [ishiki-emo.com/mojicast](https://ishiki-emo.com/mojicast/)** — できること・はじめかた・いま Mojicast で配信中のチャンネル（[English](https://ishiki-emo.com/mojicast/en/)）

[![1対1コラボ字幕のデモ — クリックでデモ動画へ](docs/images/hero_video.jpg)](https://youtu.be/GObqilowmkU)

<p align="center">▶ <b><a href="https://youtu.be/GObqilowmkU">30秒デモ動画を見る（YouTube）</a></b> — 2人の字幕・翻訳・エフェクトが動く様子<br>
テスト協力: <a href="https://x.com/oftunlab">絵咲まくらさん</a></p>

| コックピット（メイン画面） | 1対1コラボ中（自分/相手の見た目を個別に割当） |
|---|---|
| ![コックピット](docs/images/cockpit_solo.png) | ![コラボ中のコックピット](docs/images/cockpit_collab.png) |

📖 **画像つきの詳しい使い方は [docs/MANUAL.md](docs/MANUAL.md)**（配布版には同内容の `マニュアル.html` を同梱）

## 🔍 逆引き — やりたいことから探す

| やりたいこと | 見る場所 |
|---|---|
| とにかく動かしたい | [使い方（配布版）](#使い方配布版) |
| OBS に字幕を出したい | [マニュアル 5章](docs/MANUAL.md#5-obs-に字幕を出す) |
| TikTok LIVE Studio に字幕を出したい | キャプチャ用の字幕窓 — [マニュアル 5章](docs/MANUAL.md#ブラウザソースが使えない配信ソフトtiktok-live-studio-など) |
| 字幕の見た目を手早く変えたい | 「字幕の見た目」の切替 — [マニュアル 3章](docs/MANUAL.md#字幕の見た目) |
| 新しい画面が合わない・前の画面に戻したい | ヘッダーの「旧UI」— [マニュアル 3章](docs/MANUAL.md#新ui旧ui) |
| 自分だけの字幕デザインを作りたい | [スタイル・レイアウト作成ガイド](docs/STYLE_GUIDE.md) |
| 漫画みたいな吹き出しで字幕を出したい | [マニュアル 7章 吹き出し字幕](docs/MANUAL.md#7-吹き出し字幕) |
| 「ありがとう」でキラキラを飛ばしたい | [エフェクトガイド](docs/EFFECT_GUIDE.md) |
| 「やばい」を言った回数を数えて画面に出したい | カウンター — [マニュアル 6章](docs/MANUAL.md#-カウンター) |
| 字幕を傾けて立体的に見せたい | 字幕の3D — [マニュアル 6章](docs/MANUAL.md#-字幕の3d) |
| AI に頼んで字幕の見た目や単語を調整したい | AI連携 — [マニュアル 4章](docs/MANUAL.md#-ai連携) |
| Stream Deck のボタンで操作したい | [マニュアル 4章 Stream Deck と接続する](docs/MANUAL.md#stream-deck-と接続する) |
| 名前・ゲーム名が誤認識される | 認識させる単語 — [マニュアル 6章](docs/MANUAL.md#-単語4種類) |
| 英語・中国語などの字幕も併記したい | [マニュアル 8章](docs/MANUAL.md#8-翻訳の併記) |
| 英語＋中国語のように2〜3言語を同時に出したい | [マニュアル 8章](docs/MANUAL.md#複数の言語を同時に表示) |
| 日本語を出さず訳文だけの字幕にしたい | 表示モード「翻訳のみ」— [マニュアル 8章](docs/MANUAL.md#8-翻訳の併記) |
| VRChatのチャットボックスに字幕を出したい | VRChat連携 — [マニュアル 4章](docs/MANUAL.md#-vrchat連携) |
| 日本語以外の言語で配信したい | 多言語モデル — [マニュアル 4章](docs/MANUAL.md#-声の聞き取り) |
| 海外の配信を日本語字幕で見たい | 多言語認識＋翻訳先=日本語 — [マニュアル 8章](docs/MANUAL.md#8-翻訳の併記) |
| コラボ相手の字幕も出したい | [マニュアル 9章](docs/MANUAL.md#9-1対1コラボ字幕) |
| 歌枠で歌詞みたいに散らしたい | リリックビデオ風字幕 — [スタイルガイド 4章](docs/STYLE_GUIDE.md#4-レイアウトボックスの項目とコツ) |
| 作ったスタイルを配りたい・もらいたい | mojipack — [スタイルガイド 7章](docs/STYLE_GUIDE.md#7-書き出し取り込みmojipack-みんなで使おう) |
| 配信後の文字起こしが欲しい | 字幕ログ — [マニュアル 10章](docs/MANUAL.md#字幕ログ文字起こし) |
| 設定をバックアップしたい | `data\` をコピーするだけ — [マニュアル 10章](docs/MANUAL.md#10-フォルダとアップデート) |
| 動作が重い | 認識モデルを「多言語」に（負荷約1/3）— [マニュアル 11章](docs/MANUAL.md#11-困ったときは) / [テクニカルガイド](docs/TECH_GUIDE.md) |
| うまく動かない | [マニュアル 11章](docs/MANUAL.md#11-困ったときは) |

## 特長

- 🎙 **日本語音声認識**（ReazonSpeech k2）— ホットワード登録で固有名詞の誤認識を軽減
- 🌏 **多言語認識**（SenseVoice）— 中・英・日・韓・広東語。CPU負荷が軽く、
  低スペック機の軽量モードとしても使える
- ✍️ **句読点の自動付与**（日本語 BERT）・**数字の算用数字化**（三十五→35、1万5000円）
- 🌐 **翻訳の併記** — 英訳（FuguMT）／中国語（簡体字・台湾繁体字・香港繁体字）・インドネシア語・
  ポルトガル語・スペイン語・トルコ語・日本語・韓国語〔試験的〕（M2M-100 ＋ OpenCC）を切替可能。認識言語×翻訳先から使用モデルを自動選択
  （中国語認識＋英訳=中→英 など）。配信用語の組み込み辞書つき（配信→stream / 直播 等）。
  **最大3言語を同時に表示**でき（例: 英語＋中国語＋韓国語）、訳文の見た目は言語ごとにも変えられる。
  翻訳字幕は本文と独立して見た目を調整可能。**表示モード「翻訳のみ」**で日本語なしの
  訳文だけの字幕にもできる。※軽量ローカルモデルのため訳質は「それなり」
  （固有名詞は英訳固定語で補正・[伸ばす余地](docs/TECH_GUIDE.md#精度と伸ばす余地)あり）
- 🎧 **1対1コラボ字幕** — Discord 等の通話音声から**相手の字幕も表示**
  （WASAPI プロセスループバックで通話アプリの音だけを取り込み。相手側の準備は一切不要・仮想ケーブルも不要）
- 🗂 **単語プロファイル** — 雑談用・ゲーム用・歌枠用など、配信の性質ごとに単語セットを切替。
  ゲームの技名など数千語は **CSV / JSON で一括登録**（Excel の Shift_JIS もOK・英訳も同時登録）
- ✨ **エフェクト/スタイル** — 単語装飾・パーティクル・プリセット・レイアウト。
  `.mojipack` ファイルでスタイルの配布・取り込みも可能
- 💬 **吹き出し字幕** — 漫画風の吹き出しで字幕を表示。尻尾がアバターを向き、形4種・横書き/縦書き・
  前の発話を残して積み重ねる／散らす表示に対応（[マニュアル 7章](docs/MANUAL.md#7-吹き出し字幕)）
- 🎉 **リアクション演出**〔実験的〕 — 笑い声・拍手などを聞き取って画像やパーティクルを表示
- 🔢 **カウンター** — 「やばい」を言った回数・笑った回数・黙っている秒数を数えて画面に常駐表示。
  節目（10回ごと など）で別のカウンターやシーン切替につなげられる（[マニュアル 6章](docs/MANUAL.md#-カウンター)）
- 🧊 **字幕の3D** — 字幕を枠ごと傾けて壁や床に貼ったような奥行きを出す。文字の厚みも付けられる
- 🤖 **AI連携（MCP）** — Claude・ChatGPT（Codex）・Gemini（Antigravity）から、字幕のデザイン・レイアウト・
  単語・演出を言葉で調整（専用の接続キーが必要・伏せ字は外せない。[マニュアル 4章](docs/MANUAL.md#-ai連携)）
- 🎛 **Stream Deck プラグイン** — 認識の開始・停止、字幕クリア、シーン切替、カウンターの＋1 などをボタンで
  （リリースに別ファイルで添付。[マニュアル 4章](docs/MANUAL.md#stream-deck-と接続する)）
- 🎬 **OBS 連携** — ブラウザソースに URL を入れるだけ。貼る前に「配信プレビュー」で実寸確認
- 🥽 **VRChat連携** — 字幕（文字起こし／訳文）をVRChatのチャットボックスへOSC送信。
  VRChat内の会話支援やイベント登壇に。配信とは独立して使用可能
- 🎛 **配信者向けUI** — コックピット（字幕の見た目・配信プレビュー）／スタジオ／アプリ設定の3画面。
  ライト基調（ヘッダーの 🌙/☀ でダーク切替可・字幕の色には非干渉）。v1.0.0 で全面リニューアルし、
  ヘッダーの「旧UI」でいつでも前の画面に戻せる
- 🔌 **完全オフライン** — 音声もテキストも外部送信なし（AI連携を使うときは、AI に渡した情報だけがその AI のサービスに送られます）
- 🖥 **Windows / Mac（Apple Silicon）でダブルクリック起動**（配布版は Python 不要。Windows はインストーラ版 約45MB／Zip 版 約66MB。
  Mac 版は 1対1コラボ・VRChat連携を除く機能に対応）

## 仕組み

```
マイク → VAD → 音声認識 → 単語置換 → 数字正規化 → 句読点 ┬→ 字幕(OBSオーバーレイ)
      (Silero)  (k2)     (ホットワード) (numnorm)   (BERT) └→ 英訳(FuguMT) ┘
```

推論はすべて軽量ランタイムで動きます（**PyTorch / Transformers 非依存**）:

| 処理 | モデル | ランタイム |
|---|---|---|
| 音声認識（日本語） / VAD | ReazonSpeech k2 v2 / Silero VAD | sherpa-onnx |
| 音声認識（多言語） | SenseVoice small（中英日韓粤・句読点/数字内蔵） | sherpa-onnx |
| 句読点（日本語特化時） | 日本語BERT（ONNX変換済み） | ONNX Runtime |
| 英訳 | FuguMT ja-en（CTranslate2変換済み） | CTranslate2 + SentencePiece |
| 多方向翻訳 | M2M-100 418M（int8）＋ OpenCC（地域表記） | CTranslate2 + SentencePiece |

認識モデルと翻訳先は「アプリ設定」で切替でき、認識言語×翻訳先から使うモデルが自動選択されます。

内部は pywebview のデスクトップ窓＋ローカル HTTP/SSE サーバで、OBS 用オーバーレイと
設定 UI を同じサーバから配信します。英訳（FuguMT）は Transformer による生成型の
ニューラル機械翻訳で、いわゆる「生成 AI」を部品として利用しています。

利用するモデル・ライブラリとそのライセンスは [CREDITS.md](CREDITS.md) を参照してください。

翻訳まわりの実測（4言語の速度・失敗の仕方・効いた対策）は
**[ローカル翻訳の実測レポート](docs/TRANSLATION_REPORT.md)** にまとめています。
CPUだけでリアルタイム翻訳を作るときの参考にどうぞ。

## 動作環境

| | 最低 | 推奨 |
|---|---|---|
| OS | Windows 10 2004 以降（64bit） | Windows 11 |
| CPU | 4コア8スレッド・AVX2対応（2017年以降の Core i5 / Ryzen 5 相当） | Ryzen 7000/9000（最適）/ Intel 12世代以降・AVX-512対応の10〜11世代 |
| メモリ | 8GB | 16GB |
| ストレージ | 空き5GB | SSD |

負荷の本体は int8 の ONNX 推論のため、コア数より **CPU の世代**（AVX-512 VNNI / AVX-VNNI 対応）が
効きます。世代別の適性表・実測データは [docs/TECH_GUIDE.md](docs/TECH_GUIDE.md) を参照。
ほか: マイク / WebView2（Win11標準搭載） / 初回のみネット接続（モデル約1.2GB DL）。
OBS併用時はGPUエンコード（NVENC / AMF）推奨。開発には Python 3.11。

## 使い方（配布版）

1. [リリース](../../releases)の `Mojicast-v*-setup.exe` を実行してインストール（管理者権限不要）
   - インストールしたくない場合は Zip 版（`Mojicast-v*-win-x64.zip`）をローカルに解凍して `Mojicast.exe` を起動
2. スタートメニューの「Mojicast」で起動
3. マイクを選んで ▶開始 / OBS のブラウザソースに `http://localhost:8765`

以前の Zip 版を使っていた場合は、インストール先に今の Mojicast フォルダを選ぶか、
初回起動時の「以前の Mojicast から引き継ぐ」案内で設定・単語・モデルを引き継げます。

初回の ▶開始 時に AI モデル（約1.2GB）を自動ダウンロードします。以降はオフラインで動作します。
詳しい操作は同梱の `マニュアル.html` を参照。

## 開発セットアップ

```bash
git clone <this-repo>
cd mojicast
python -m venv .venv && . .venv/Scripts/activate   # Windows

# 依存を入れる（torch / transformers / ReazonSpeechパッケージは不要）
pip install -r requirements.txt

# 起動
python app.py
```

句読点・翻訳は変換済みモデル（ONNX / CTranslate2）を Hugging Face の配布リポジトリ
（[mojicast-punct-onnx](https://huggingface.co/ishiki-emo/mojicast-punct-onnx) /
[mojicast-fugumt-ja-en-ct2](https://huggingface.co/ishiki-emo/mojicast-fugumt-ja-en-ct2) /
[mojicast-m2m100-ct2](https://huggingface.co/ishiki-emo/mojicast-m2m100-ct2)）
から取得します。認識モデル（k2 / SenseVoice）は各配布元から取得します。
モデルを変換し直す場合のみ `tools/convert_models.py` を使ってください
（このときだけ torch / transformers が必要）。移行時の品質検証は
`bench/regression_diff.py`（実配信ログでの新旧比較）で行います。

## 配布用パッケージ（PyInstaller）

```powershell
pyinstaller --noconfirm Mojicast.spec
.\build_bundle.ps1 -NoModels    # 軽量版（モデル無し・初回DL・約0.22GB / Zip 約91MB）
.\build_bundle.ps1              # 同梱版（モデル込み・完全オフライン・約1.7GB）
.\smoke_test.ps1 -Fresh         # リリース前検証（新規ユーザーのDL経路を再現）
.\make_release_zip.ps1          # Zip 版（ポータブル）
.\make_installer.ps1            # インストーラ版 setup.exe ＋ 配布用 ZIP（Inno Setup 6 が必要）
```

詳細は [STUDIO_README.md](STUDIO_README.md)。

## リポジトリ構成

| パス | 内容 |
|---|---|
| `app.py` | エントリポイント（pywebview 窓） |
| `app_server.py` | ローカル HTTP/SSE サーバ・設定/プロファイル/mojipack API |
| `engine.py` | 認識エンジン（VAD→ASR→後処理→翻訳・多言語/コラボ対応） |
| `asr_model.py` / `punct.py` / `translate.py` | 各モデルのローダと推論 |
| `vocab.py` / `numnorm.py` | ホットワード語彙処理 / 漢数字→算用数字の正規化 |
| `wordstore.py` | ユーザーデータ（data/）の管理・単語プロファイルの合成 |
| `overlay.html` / `ui/` | OBS オーバーレイと GUI（コックピット / スタジオ / アプリ設定・ライト基調/ダーク切替） |
| `defaults/` | 既定データ（初回に個人環境へ複製される種） |
| `tools/` | モデル変換（ONNX / CTranslate2 化・開発時のみ） |
| `bench/` | 移行ベンチ・回帰diff（アプリ非組込） |
| `apppaths.py` | 実行時パス解決（開発/凍結 両対応） |
| `Mojicast.spec` / `build_bundle.ps1` / `smoke_test.ps1` | 配布ビルドと検証 |
| `ROADMAP.md` / `COLLAB_DESIGN.md` | 将来構想・コラボ字幕の設計メモ |

設定・単語帳などの実行時データは `data/` フォルダに集約され、各自の環境で
生成・編集されるもので、リポジトリには含まれません（初回起動時に `defaults/` から複製。
旧バージョンでルート直下にあったデータは初回起動時に `data/` へ自動移行）。
バックアップは `data/` フォルダのコピーだけで済みます。

## ライセンス

- 本アプリのコード: [MIT License](LICENSE)
- 利用する AI モデル・ライブラリ・フォント: それぞれ個別のライセンス（[CREDITS.md](CREDITS.md)）

翻訳モデル FuguMT は CC BY-SA 4.0 のため、変換済みモデルの配布リポジトリは
同ライセンスを継承し原作者クレジットを掲載しています。モデルを同梱した配布物を
作る場合も各ライセンスの遵守が必要です（詳細は [CREDITS.md](CREDITS.md)）。

## Code signing policy

Free code signing provided by [SignPath.io](https://about.signpath.io/), certificate by [SignPath Foundation](https://signpath.org/)

Windows 版のコード署名を [SignPath Foundation](https://signpath.org/) に再申請する予定です。
承認後は、[SignPath.io](https://about.signpath.io/) の無償コード署名（証明書は SignPath Foundation）を使い、
次の方針で署名します。**現在の配布物は未署名です。**

We plan to re-apply to SignPath Foundation for free code signing of the Windows build.
Once approved, the Windows binaries will be signed with a certificate
by [SignPath Foundation](https://signpath.org/) through [SignPath.io](https://about.signpath.io/),
under the policy below. **Current releases are not signed.**

- 署名するのは、GitHub Actions 上でこのリポジトリのソースからビルドした Windows 版の `Mojicast.exe` と
  インストーラ（`Mojicast-v*-win-x64-setup.exe`）だけです。署名には毎回、下記の承認者による手動承認が必要です。
  Only `Mojicast.exe` and the installer built from this repository by GitHub Actions are signed, and every
  signing request is approved manually by an approver listed below.
- 同梱しているサードパーティのライブラリ（DLL 等）は署名しません。Mac 版は対象外です。
  Bundled third-party libraries are not signed. The macOS build is out of scope.

| Role | Members |
|---|---|
| Committers and reviewers | [ishiki-emo](https://github.com/ishiki-emo) |
| Approvers | [ishiki-emo](https://github.com/ishiki-emo) |

- Mojicast は個人開発です。外部からのプルリクエストは、マージ前に必ず上記レビュアーが確認します。
  Pull requests from outside contributors are always reviewed by a reviewer before merging.
- チームメンバーは GitHub で多要素認証（MFA）を有効にしています（SignPath でも有効にします）。
  All team members use multi-factor authentication on GitHub (and will on SignPath).
- プライバシー: [Privacy policy](docs/PRIVACY.md)

### 配布物の来歴の確認 / Verifying build provenance

v1.2.0 より後の Windows 版（Zip・インストーラ）には、GitHub の
[artifact attestation](https://docs.github.com/actions/security-for-github-actions/using-artifact-attestations)
を付けています。「このリポジトリのソースから GitHub Actions がビルドしたもので、開発者の手元で
作ったり手を加えたりしたものではない」ことを、[GitHub CLI](https://cli.github.com/) で確かめられます。

Windows builds released after v1.2.0 carry a GitHub artifact attestation. You can check that a file
was built from this repository by GitHub Actions (not on a developer's machine) with the GitHub CLI:

```
gh attestation verify Mojicast-v<version>-win-x64-setup.exe --repo ishiki-emo/mojicast
```

Mac 版は対象外です（手元でビルドしています）。The macOS build is not covered.

## プライバシーポリシー

音声・字幕・設定は外部に送信しません。外部との通信は、AIモデルのダウンロード（Hugging Face）と
更新の確認（GitHub）の2種類だけです。詳しくは [プライバシーポリシー / Privacy Policy](docs/PRIVACY.md)。

## 作者・お問い合わせ

作者: **癒色えも**

不具合報告・要望・感想はお気軽にどうぞ。報告の際は、アプリ設定の「情報・連絡先」に表示される
**バージョン番号**もあわせてお知らせいただけると調査がスムーズです。

| 窓口 | 用途 |
|---|---|
| 💬 [Discord](https://discord.gg/Qmx7Mrf6TE) | 使い方の質問・要望・雑談（コミュニティ） |
| 🐙 [GitHub Issues](https://github.com/ishiki-emo/mojicast/issues) | 不具合報告・機能要望（推奨） |
| 𝕏 [X @ishiki_emo](https://x.com/ishiki_emo) | 作者へ直接ひとこと・最新情報 |

アプリ内でも **アプリ設定 → 情報・連絡先** から上記リンクをブラウザで開けます。
新しいバージョンが出るとコックピットにお知らせが表示され、同画面の「更新を確認」からも手動確認できます。

## 免責・ご利用にあたって

- **無保証**: 本アプリは MIT ライセンスで「現状有姿（AS IS）」で提供されます。動作・認識・翻訳の精度は保証されず、
  ご利用はご自身の責任でお願いします。本アプリの利用により生じたいかなる損害についても作者は責任を負いません。
- **配信での表示**: 音声認識・翻訳・伏せ字（禁止ワード）は**完全ではなく**、誤認識・誤訳・伏せ字の取りこぼしが
  起こり得ます。配信に不適切な語が表示されないよう、大事な場面はご自身でも確認してください。
- **コラボ相手の声**: 1対1コラボは**相手の声を字幕化・ログ保存**します。録音・プライバシーに関わるため、
  **相手の同意を得たうえで**ご利用ください。
- **AIモデル・ライセンス**: 初回にダウンロードされるモデルは各配布元のもので、各ライセンスに従います（[CREDITS.md](CREDITS.md)）。
  特に翻訳モデル FuguMT は CC BY-SA 4.0 で、再配布時は各条件の遵守が必要です。
- **商標・非提携**: OBS / Discord / ReazonSpeech / VRChat 等の名称は各権利者に帰属し、本プロジェクトとは提携関係にありません。
- **ベータ版**: 開発中のため、予告なく仕様変更や不具合が生じる可能性があります。

<details>
<summary><b>Disclaimer (English)</b></summary>

- **No warranty**: Mojicast is provided under the MIT License, "AS IS". Recognition and translation accuracy are not guaranteed; use it at your own risk. The author is not liable for any damages arising from its use.
- **On-stream display**: Speech recognition, translation, and word masking are **not perfect** — misrecognition, mistranslation, and missed masking can occur. Please double-check important moments yourself so nothing inappropriate is shown.
- **Your collab partner's voice**: 1-on-1 collab **captions and logs your partner's voice**. As this involves recording and privacy, please use it **only with your partner's consent**.
- **AI models & licenses**: Models downloaded on first run come from their original distributors and follow their respective licenses (see [CREDITS.md](CREDITS.md)). In particular, the FuguMT translation model is CC BY-SA 4.0; redistribution must comply with its terms.
- **Trademarks & non-affiliation**: OBS, Discord, ReazonSpeech, VRChat and other names belong to their respective owners; this project is not affiliated with them.
- **Beta**: As this is under active development, specifications may change and bugs may occur without notice.

</details>

<details>
<summary><b>免责声明 / 使用须知（简体中文）</b></summary>

- **无担保**: Mojicast 以 MIT 许可证「按现状（AS IS）」提供。识别与翻译的准确性不作保证，使用需自担风险。因使用本应用产生的任何损失，作者概不负责。
- **直播中的显示**: 语音识别、翻译、屏蔽词（打码）**并不完美**，可能出现误识别、误翻译、漏打码。请在重要场合自行确认，避免显示不当内容。
- **连麦对方的声音**: 1对1连麦会**将对方的声音转为字幕并记录日志**。这涉及录音与隐私，请**在取得对方同意后**使用。
- **AI模型与许可**: 首次运行时下载的模型来自各自的发布方，遵循各自的许可（见 [CREDITS.md](CREDITS.md)）。其中翻译模型 FuguMT 为 CC BY-SA 4.0，再分发时需遵守其条款。
- **商标与非关联**: OBS / Discord / ReazonSpeech / VRChat 等名称归各自权利人所有，本项目与其无关联关系。
- **测试版**: 本应用仍在开发中，可能在未事先通知的情况下更改规格或出现缺陷。

</details>
