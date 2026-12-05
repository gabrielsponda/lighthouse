"""Theme classifier (no AI): weighted keyword rules over name + description + Roblox genre.

A game can have several themes. Name hits weigh 3, description hits 1, genre hits 1; a theme needs a score >= 2,
so one stray word in a long description is not enough. Edit THEMES to add or tune themes; `queries` are the
search phrases used for external signals (YouTube Shorts, Google Trends) for that theme.
"""
import re

THEMES = {
    "kaiju-criaturas": {"kw": ["kaiju", "godzilla", "creature", "creatures", "monster", "monsters", "titan", "dinosaur", "dino",
                               "feral", "beast", "sonaria", "mech", "mechs", "dragon"], "queries": ["roblox kaiju", "roblox monster game"]},
    "clean-restore": {"kw": ["clean", "cleaning", "wash", "restore", "repair", "scrub", "trash", "garbage", "janitor", "tidy",
                             "dirt", "mess", "power wash"], "queries": ["roblox clean the", "roblox cleaning game"]},
    "for-animals": {"kw": ["for animals", "for monsters", "for chiikawas", "for dinos", "feed a", "feed the"], "queries": ["roblox for animals"]},
    "throw-launch": {"kw": ["throw", "launch", "into space", "snipe", "fling", "yeet", "catapult", "shoot arrows"], "queries": ["roblox throw game"]},
    "grow-evolve": {"kw": ["grow", "+1", "evolve", "evolution", "raise a", "get bigger", "get tinier", "heat a", "melt", "level up every"],
                    "queries": ["roblox +1 every second", "roblox grow a"]},
    "steal-heist": {"kw": ["steal", "heist", "rob ", "robbery", "bank", "vault", "thief", "criminal", "loot", "raid"],
                    "queries": ["roblox steal a", "roblox heist"]},
    "ragdoll-fisica": {"kw": ["ragdoll", "crash", "physics", "realistic", "destruction", "destroy", "traps", "bike crash"],
                       "queries": ["roblox ragdoll", "roblox realistic crash"]},
    "anomaly": {"kw": ["anomaly", "anomalies", "exit 8", "spot the difference"], "queries": ["roblox anomaly"]},
    "horror": {"kw": ["horror", "scary", "creepy", "nightmare", "haunted", "skinwalker", "backrooms", "monster hunts", "jumpscare"],
               "queries": ["roblox horror"]},
    "sobrevivencia-dias": {"kw": ["99 nights", "100 days", "100 miles", "nights in", "days at", "survive", "survival", "stay the night",
                                  "overnight", "zombie", "apocalypse"], "queries": ["roblox survive 100 days", "roblox 99 nights"]},
    "tycoon": {"kw": ["tycoon", "empire", "factory", "business", "idle", "money per"], "queries": ["roblox tycoon"]},
    "tower-defense": {"kw": ["tower defense", " td", "defend the base"], "queries": ["roblox tower defense"]},
    "rng-cartas": {"kw": ["rng", "card", "cards", "opening", "spin", "gacha", "roll", "lucky"], "queries": ["roblox rng"]},
    "anime": {"kw": ["anime", "jujutsu", "slayer", "piece", "bizarre", "stand", "naruto", "dragon ball", "one punch", "hunter"],
              "queries": ["roblox anime game"]},
    "pvp-luta": {"kw": ["pvp", "fight", "duel", "mma", "punch", "battle", "battlegrounds", "ffa", "arena", "combat", "boxing"],
                 "queries": ["roblox battlegrounds"]},
    "party-social": {"kw": ["party", "guess", "trivia", "quiz", "draw", "fake a player", "hide", "cheat during", "imposter", "chess",
                            "fashion", "judges", "name them"], "queries": ["roblox party game"]},
    "coop-trabalho": {"kw": ["co-op", "coop", "together", "2 player", "two player", "carry", "deliver", "moving", "crew", "work at",
                             "shift", "job"], "queries": ["roblox co-op game", "roblox 2 player"]},
    "veiculos": {"kw": ["car", "cars", "bike", "plane", "drive", "driving", "offroad", "taxi", "truck", "racing", "race"],
                 "queries": ["roblox car game"]},
    "loja-cozinha": {"kw": ["shop", "store", "cook", "cooking", "bakery", "pizza", "barber", "restaurant", "cafe", "sell"],
                     "queries": ["roblox restaurant game"]},
    "obby": {"kw": ["obby", "parkour", "climb", "tower of", "platformer", "escape"], "queries": ["roblox obby"]},
    "pesca": {"kw": ["fish", "fishing", "fisch", "rod"], "queries": ["roblox fishing"]},
    "roleplay-vida": {"kw": ["roleplay", " rp", "life", "family", "city", "town", "house", "brookhaven"], "queries": ["roblox roleplay"]},
}
GENRE_HINTS = {"Survival": ["sobrevivencia-dias", "horror"], "Strategy": ["tower-defense"], "Shooter": ["pvp-luta"],
               "Party & Casual": ["party-social"], "Obby & Platformer": ["obby"], "Roleplay & Avatar Sim": ["roleplay-vida"],
               "Sports & Racing": ["veiculos"]}

_RX = {t: [(k, re.compile(r"(?<![a-z])" + re.escape(k.strip()) + r"(?![a-z])")) for k in v["kw"]] for t, v in THEMES.items()}


def classify(name, desc="", genre="", min_score=2):
    """Return {theme: score} for themes scoring >= min_score."""
    n, d = (name or "").lower(), (desc or "").lower()[:400]
    out = {}
    for t, rules in _RX.items():
        s = sum(3 for _, rx in rules if rx.search(n)) + min(3, sum(1 for _, rx in rules if rx.search(d)))
        s += 1 if t in GENRE_HINTS.get(genre or "", []) else 0
        if s >= min_score: out[t] = s
    return out


def themes_of(name, desc="", genre=""):
    c = classify(name, desc, genre)
    return sorted(c, key=c.get, reverse=True) or ["outros"]


# TikTok hashtag per theme (TikTok keyword search is blocked for the data provider; hashtags work).
TIKTOK_TAGS = {"kaiju-criaturas": "robloxkaiju", "clean-restore": "robloxclean", "for-animals": "throwfoodforanimals",
               "throw-launch": "robloxthrow", "grow-evolve": "robloxgrow", "steal-heist": "robloxsteal", "ragdoll-fisica": "robloxragdoll",
               "anomaly": "robloxanomaly", "horror": "robloxhorror", "sobrevivencia-dias": "99nightsintheforest", "tycoon": "robloxtycoon",
               "tower-defense": "robloxtowerdefense", "rng-cartas": "robloxrng", "anime": "robloxanime", "pvp-luta": "robloxbattlegrounds",
               "party-social": "robloxpartygame", "coop-trabalho": "robloxcoop", "veiculos": "robloxcars", "loja-cozinha": "robloxrestaurant",
               "obby": "robloxobby", "pesca": "robloxfishing", "roleplay-vida": "robloxroleplay"}


def all_queries():
    return {t: v["queries"] for t, v in THEMES.items()}
