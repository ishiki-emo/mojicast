"""最初から入っているデザイン・レイアウト・シーンの名前を画面の言語で出す（builtin_names）"""
import json
import os
import unittest

import builtin_names as bn

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FILES = {"preset": ("presets.json", "presets"), "box": ("boxes.json", "boxes"),
         "scene": ("scenes.json", "scenes")}


def _defaults(kind):
    name, key = FILES[kind]
    with open(os.path.join(ROOT, "defaults", name), encoding="utf-8") as f:
        return json.load(f)[key]


class BuiltinNamesTest(unittest.TestCase):
    def test_table_matches_defaults(self):
        # 既定の文言を変えたら表も直す（ずれると訳されなくなる）
        for kind in FILES:
            items = _defaults(kind)
            assert {x["id"] for x in items} == set(bn.TABLE[kind])
            for x in items:
                assert bn.TABLE[kind][x["id"]]["ja"] == (x["name"], x["desc"])
                for lang in bn.LANGS:
                    name, desc = bn.TABLE[kind][x["id"]][lang]
                    assert name and desc

    def test_translated_names_are_unique(self):
        # 戻すときに取り違えないよう、同じ種類の中で訳名がかぶらない
        for kind, table in bn.TABLE.items():
            for lang in bn.LANGS:
                names = [t[lang][0] for t in table.values()]
                assert len(names) == len(set(names)), (kind, lang)

    def test_localize_and_back(self):
        for kind in FILES:
            items = _defaults(kind)
            for lang in ("en", "zh"):
                shown = bn.localize(kind, items, lang)
                assert all(s["name"] != x["name"] for s, x in zip(shown, items))
                assert bn.delocalize(kind, shown) == items
            assert items == _defaults(kind)  # 元の一覧は変えない

    def test_ja_and_unknown_lang_untouched(self):
        items = _defaults("preset")
        assert bn.localize("preset", items, "ja") == items
        assert bn.localize("preset", items, "fr") == items

    def test_renamed_and_custom_items_kept(self):
        items = [
            {"id": "standard", "name": "いつもの", "desc": "白太字＋黒フチ。どんな映像にも合う定番"},
            # 既定から複製したもの（id が違う）は説明が同じでも訳さない
            {"id": "custom-1", "name": "漫画", "desc": "白太字＋黒フチ。どんな映像にも合う定番"},
        ]
        shown = bn.localize("preset", items, "en")
        assert shown[0]["name"] == "いつもの"
        assert shown[0]["desc"].startswith("Bold white")
        assert shown[1] == items[1]

    def test_delocalize_from_other_language(self):
        # 英語で開いた一覧を、中国語に切り替えたあとで保存しても日本語に戻る
        shown = bn.localize("box", _defaults("box"), "en")
        assert bn.delocalize("box", shown) == _defaults("box")

    def test_delocalize_tolerates_bad_input(self):
        assert bn.delocalize("preset", None) is None
        assert bn.delocalize("preset", [1, "x", {"name": "Standard"}]) == [1, "x", {"name": "Standard"}]


if __name__ == "__main__":
    unittest.main()
