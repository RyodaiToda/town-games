"""街ごとのランドマーク表を短く書くための共通部品。

街のモジュール (umeda_landmarks.py など) は LANDMARKS / OVERRIDES / EXACT / RIVER_WIDTH / STREETS を定義して、
最後に `building_override, star_places, extras = generic_landmarks.bind(globals())` と書くだけでよい。
木・小物の置き方は niihama_landmarks.extras() と共通 (太鼓台と煙突は置かない)。
"""
import niihama_landmarks as base


def bind(g, big_trees=(), torii=None):
    def building_override(name):
        return base.building_override(name, g["OVERRIDES"], g.get("EXACT", set()))

    def star_places(places):
        return base.star_places(places, g["LANDMARKS"])

    def extras(ctx):
        return base.extras(ctx, big_trees=tuple(big_trees), chimneys=None, torii=torii, taiko=[])

    return building_override, star_places, extras
