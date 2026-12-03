"""最初から入っているデザイン・レイアウト・シーンの名前と説明を、画面の言語で出す。

保存データ（data/*.json）は日本語のまま変えない。音声コマンドなどが名前で照合しているため。
画面へ渡すときだけ訳し（localize）、画面から一覧ごと送り返されたときに元の日本語へ戻す
（delocalize）。訳すのは「id が既定のもので、名前（説明）が既定のまま」のときだけで、
利用者さんが付け直した名前はどの言語でもそのまま出す。
"""

# kind -> id -> 言語 -> (名前, 説明)。ja は defaults/*.json と同じ文言（テストで突き合わせる）
TABLE = {
    "preset": {
        "standard": {
            "ja": ("スタンダード", "白太字＋黒フチ。どんな映像にも合う定番"),
            "en": ("Standard", "Bold white with a black outline. A classic that fits any video"),
            "zh": ("标准", "白色粗体＋黑色描边。适合任何画面的经典款"),
        },
        "cute": {
            "ja": ("キュート", "まる文字風＋ピンク、ぽよんと登場"),
            "en": ("Cute", "Rounded pink letters with a bouncy entrance"),
            "zh": ("可爱", "圆润字体＋粉色，弹跳登场"),
        },
        "cyber": {
            "ja": ("サイバー", "ネオン発光。テック系・ゲーム配信に"),
            "en": ("Cyber", "Neon glow. For tech and gaming streams"),
            "zh": ("赛博", "霓虹发光。适合科技・游戏直播"),
        },
        "elegant": {
            "ja": ("エレガント", "明朝体＋金の光。上品な雰囲気"),
            "en": ("Elegant", "Serif letters with a golden glow. A refined look"),
            "zh": ("优雅", "明朝体＋金色光晕。高雅的氛围"),
        },
        "collab": {
            "ja": ("コラボ（小さめ）", "小さめでも読みやすいUD文字。左右ハーフのレイアウトと一緒に"),
            "en": ("Collab (small)", "UD font that stays readable when small. Pair with the half-screen layouts"),
            "zh": ("联动（小号）", "小号也易读的 UD 字体。搭配左右半屏布局使用"),
        },
        "telop": {
            "ja": ("極太テロップ", "バラエティ番組風の黄色極太"),
            "en": ("Variety Bold", "Extra-bold yellow, like a TV variety show"),
            "zh": ("综艺特粗", "综艺节目风格的黄色特粗字"),
        },
    },
    "box": {
        "none": {
            "ja": ("フリー（枠なし）", "画面下から積み上げる従来スタイル"),
            "en": ("Free (no frame)", "The classic style, stacking up from the bottom"),
            "zh": ("自由（无边框）", "从画面底部向上堆叠的传统样式"),
        },
        "lower": {
            "ja": ("下部バー", "画面下の帯。ニュース番組風"),
            "en": ("Lower bar", "A band at the bottom, news style"),
            "zh": ("底部横条", "画面底部的横条。新闻节目风格"),
        },
        "card": {
            "ja": ("角丸カード", "中央下の丸カード。トーク配信向け"),
            "en": ("Rounded card", "A rounded card at bottom center. For talk streams"),
            "zh": ("圆角卡片", "底部居中的圆角卡片。适合聊天直播"),
        },
        "half-left": {
            "ja": ("左下ハーフ", "画面左半分の下段カード。コラボの相手側に"),
            "en": ("Half (bottom left)", "A card in the bottom left half. For your collab partner"),
            "zh": ("左下半屏", "画面左半边下方的卡片。用于联动的对方"),
        },
        "half-right": {
            "ja": ("右下ハーフ", "画面右半分の下段カード。コラボの自分側に"),
            "en": ("Half (bottom right)", "A card in the bottom right half. For your side in a collab"),
            "zh": ("右下半屏", "画面右半边下方的卡片。用于联动的自己一方"),
        },
        "side": {
            "ja": ("サイドログ", "右側の縦長ログ。ずっと喋る人向け"),
            "en": ("Side log", "A tall log on the right. For non-stop talkers"),
            "zh": ("侧边记录", "右侧的竖长记录。适合一直说话的人"),
        },
        "top": {
            "ja": ("上部バー", "画面上の帯。ゲーム画面を遮らない"),
            "en": ("Top bar", "A band at the top. Keeps the game view clear"),
            "zh": ("顶部横条", "画面顶部的横条。不遮挡游戏画面"),
        },
        "lyric": {
            "ja": ("リリックビデオ風字幕", "話した内容をおまかせ演出でリリックビデオ風に表示"),
            "en": ("Lyric video captions", "Shows what you say as a lyric video with automatic effects"),
            "zh": ("歌词视频风字幕", "用自动特效把说的话显示成歌词视频风格"),
        },
        "tategaki": {
            "ja": ("縦書き", "右から左へ流れる伝統的な縦書き"),
            "en": ("Vertical", "Traditional vertical writing, flowing right to left"),
            "zh": ("竖排", "从右向左排列的传统竖排"),
        },
        "bubble": {
            "ja": ("吹き出し", "漫画の吹き出しで最新の発話を表示。尻尾がアバターの方を向く"),
            "en": ("Speech bubble", "Shows your latest line in a comic bubble. The tail points at your avatar"),
            "zh": ("对话气泡", "用漫画气泡显示最新的发言。尾巴朝向虚拟形象"),
        },
        "bubble-tate": {
            "ja": ("吹き出し（縦書き）", "縦書きの吹き出し。アバターの横に置く"),
            "en": ("Speech bubble (vertical)", "A vertical speech bubble. Place it beside your avatar"),
            "zh": ("对话气泡（竖排）", "竖排的对话气泡。放在虚拟形象旁边"),
        },
    },
    "scene": {
        "talk": {
            "ja": ("雑談", "角丸カード × スタンダード。トーク配信の基本形"),
            "en": ("Chatting", "Rounded card × Standard. The basic setup for talk streams"),
            "zh": ("闲聊", "圆角卡片 × 标准。聊天直播的基本组合"),
        },
        "game": {
            "ja": ("ゲーム", "上部バー × 極太テロップ。ゲーム画面を遮らない"),
            "en": ("Gaming", "Top bar × Variety Bold. Keeps the game view clear"),
            "zh": ("游戏", "顶部横条 × 综艺特粗。不遮挡游戏画面"),
        },
        "song": {
            "ja": ("歌枠", "リリックビデオ風 × エレガント。歌配信の演出に"),
            "en": ("Singing", "Lyric video × Elegant. Effects for singing streams"),
            "zh": ("歌回", "歌词视频风 × 优雅。用于唱歌直播的演出"),
        },
    },
}

LANGS = ("ja", "en", "zh")


def localize(kind, items, lang):
    """一覧を画面の言語にした写しを返す（元の一覧は変えない）"""
    table = TABLE.get(kind, {})
    if lang == "ja" or lang not in LANGS:
        return items
    out = []
    for item in items:
        t = table.get(item.get("id")) if isinstance(item, dict) else None
        if not t:
            out.append(item)
            continue
        item = dict(item)
        (ja_name, ja_desc), (name, desc) = t["ja"], t[lang]
        if item.get("name") == ja_name:
            item["name"] = name
        if item.get("desc") == ja_desc:
            item["desc"] = desc
        out.append(item)
    return out


def delocalize(kind, items):
    """画面から戻ってきた一覧の、訳した名前・説明を日本語に戻す（保存の直前に呼ぶ）"""
    table = TABLE.get(kind, {})
    if not isinstance(items, list):
        return items
    out = []
    for item in items:
        t = table.get(item.get("id")) if isinstance(item, dict) else None
        if not t:
            out.append(item)
            continue
        item = dict(item)
        ja_name, ja_desc = t["ja"]
        for lang in LANGS[1:]:
            name, desc = t[lang]
            if item.get("name") == name:
                item["name"] = ja_name
            if item.get("desc") == desc:
                item["desc"] = ja_desc
        out.append(item)
    return out
