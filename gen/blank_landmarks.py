"""地図で選んだ場所 (--at) 用の空のランドマーク表。建物の高さは OpenStreetMap の階数・高さと既定値だけで決まる。"""
import generic_landmarks

LANDMARKS = []
OVERRIDES = {}
EXACT = set()
RIVER_WIDTH = {}
STREETS = []

building_override, star_places, extras = generic_landmarks.bind(globals())
