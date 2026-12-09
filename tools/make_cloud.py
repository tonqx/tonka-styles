#!/usr/bin/env python3
"""
Tonka Cloud maker.

Put resource packs (zips or folders) into a folder, run this, upload the result to a
PUBLIC GitHub repo. Everyone with Tonka Tweaks then sees every style in the Pack Mixer.

    python make_cloud.py <folder-with-packs> <output-folder> [--author "Name"]

Every pack is cut into small "styles", one per category (Diamond Sword, Crystal, Totem,
Sky, ...). Old 1.8 packs are moved to the 1.21 layout automatically. Identical styles are
only stored once.

Only use packs you made yourself or that you are allowed to share.
"""
import hashlib, io, json, os, re, sys, zipfile

TEX = "assets/minecraft/textures/"
META = b'{"pack": {"description": "Tonka Cloud style", "pack_format": 75, "min_format": 65, "max_format": 9999}}\n'
MAX_STYLE = 8 * 1024 * 1024
MAX_SKY = 19 * 1024 * 1024   # skies can be big (HD), jsDelivr serves up to 20 MB

REF = re.compile(r"([a-z0-9_.\-]+:)?(\./)?[a-zA-Z0-9_./\-]+\.(png|properties|json)")

def sky_refs(files):
    """pictures a sky definition (OptiFine .properties / FabricSkyboxes .json) points to,
    also when they are not in a sky folder - without them the sky shows up broken"""
    out = set()
    for k, v in files.items():
        low = k.lower()
        if not (low.endswith(".properties") or low.endswith(".json")) or len(v) > 512 * 1024: continue
        if not ("/sky/" in low or "skybox" in low or "fabricskyboxes" in low): continue
        d = k.rsplit("/", 1)[0] + "/" if "/" in k else ""
        m = re.match(r"assets/([^/]+)/", k)
        ns = m.group(1) if m else "minecraft"
        for r in REF.finditer(v.decode("utf-8", "ignore")):
            r = r.group()
            if r == k: continue
            if r.startswith("./"): out.add(d + r[2:])
            elif ":" in r: out.add("assets/" + r.split(":", 1)[0] + "/" + r.split(":", 1)[1])
            elif r.startswith("assets/"): out.add(r)
            elif "/" not in r: out.add(d + r)
            else:
                out.add("assets/" + ns + "/" + r); out.add(d + r)
    return out

def fname(p):
    return p.rsplit("/", 1)[-1]

# same rules as PackMixer.Category in the mod (BASE is left out on purpose)
CATS = [
    ("STONE", lambda s: re.fullmatch(r"(stone|cobblestone|smooth_stone|stone_bricks?)(_top|_side)?\..*", fname(s))),
    ("DEEPSLATE", lambda s: "deepslate" in fname(s)),
    ("SNOW", lambda s: fname(s).startswith("snow") or fname(s).startswith("powder_snow")),
    ("GRASS", lambda s: "grass" in fname(s) or "/colormap/grass" in s),
    ("SKY", lambda s: "/sky/" in s or "skybox" in s or "/environment/" in s or "fabricskyboxes" in s),
    ("FIRE", lambda s: fname(s).startswith("fire_") or fname(s).startswith("soul_fire_")),
    ("HUD", lambda s: "/gui/sprites/hud/" in s or fname(s) in ("icons.png", "widgets.png") or "crosshair" in s),
    ("INVENTORY", lambda s: "/gui/container/" in s or "/gui/sprites/container/" in s),
    ("PARTICLES", lambda s: "/particle" in s),
    ("SWORD", lambda s: "sword" in fname(s) and "diamond" not in fname(s) and "netherite" not in fname(s)),
    ("AXE", lambda s: re.fullmatch(r".*(^|_)axe[._].*", fname(s)) and "pickaxe" not in fname(s)),
    ("PICKAXE", lambda s: "pickaxe" in fname(s)),
    ("MACE", lambda s: re.fullmatch(r"(mace|heavy_core).*", fname(s))),
    ("ARMOR", lambda s: ("/equipment/" in s or "/trims/" in s or re.fullmatch(r".*(helmet|chestplate|leggings|boots|armor|armour).*", fname(s)))
        and "diamond" not in fname(s) and "netherite" not in fname(s)),
    ("DIAMOND_SWORD", lambda s: "diamond_sword" in fname(s)),
    ("NETHERITE_SWORD", lambda s: "netherite_sword" in fname(s)),
    ("DIAMOND_ARMOR", lambda s: ("/equipment/" in s and re.fullmatch(r"diamond(_overlay)?\..*", fname(s)))
        or re.fullmatch(r"diamond_(helmet|chestplate|leggings|boots)\..*", fname(s))),
    ("NETHERITE_ARMOR", lambda s: ("/equipment/" in s and re.fullmatch(r"netherite\..*", fname(s)))
        or re.fullmatch(r"netherite_(helmet|chestplate|leggings|boots)\..*", fname(s))),
    ("SHIELD", lambda s: "shield" in fname(s)),
    ("TOTEM", lambda s: "totem" in fname(s)),
    ("CRYSTAL", lambda s: "end_crystal" in fname(s) or "/end_crystal/" in s),
    ("OBSIDIAN", lambda s: "obsidian" in fname(s)),
    ("ANCHOR", lambda s: "respawn_anchor" in fname(s)),
    ("GLOWSTONE", lambda s: fname(s).startswith("glowstone")),
    ("GAP", lambda s: "golden_apple" in fname(s)),
    ("PEARL", lambda s: fname(s).startswith("ender_pearl")),
    ("POTION", lambda s: "potion" in fname(s)),
    ("BOW", lambda s: re.fullmatch(r"(bow|crossbow|arrow|spectral_arrow|tipped_arrow).*", fname(s))),
    ("XP", lambda s: fname(s).startswith("experience_bottle") or fname(s).startswith("experience_orb")),
]

OLD_ARMOR = re.compile(TEX + r"models/armor/(leather|chainmail|iron|gold|diamond|netherite|turtle)_layer_([12])(_overlay)?\.png(\.mcmeta)?")

def legacy_item(f):
    f = re.sub(r"^wood_(sword|pickaxe|axe|shovel|hoe)", r"wooden_\1", f)
    f = re.sub(r"^gold_(sword|pickaxe|axe|shovel|hoe|helmet|chestplate|leggings|boots)", r"golden_\1", f)
    for a, b in [("apple_golden", "golden_apple"), ("potion_bottle_splash", "splash_potion"), ("potion_bottle_drinkable", "potion"),
                 ("potion_bottle_lingering", "lingering_potion"), ("bow_standby", "bow"), ("fireworks", "firework_rocket")]:
        if f.startswith(a): f = f.replace(a, b, 1)
    if f.startswith("totem."): f = f.replace("totem.", "totem_of_undying.", 1)
    return f

def legacy_block(f):
    for a, b in [("fire_layer_", "fire_"), ("grass_top", "grass_block_top"), ("grass_side", "grass_block_side")]:
        if f.startswith(a): f = f.replace(a, b, 1)
    return f

def normalize(name, legacy):
    low = name.lower()
    if not legacy: return name
    if low.startswith("assets/minecraft/models/") or low.startswith("assets/minecraft/blockstates/"): return None
    if low in (TEX + "gui/widgets.png", TEX + "gui/icons.png"): return None
    m = OLD_ARMOR.fullmatch(low)
    if m:
        folder = "humanoid_leggings/" if m.group(2) == "2" else "humanoid/"
        return TEX + "entity/equipment/" + folder + m.group(1) + ("_overlay" if m.group(3) else "") + ".png" + (".mcmeta" if m.group(4) else "")
    if low.startswith(TEX + "entity/endercrystal/"):
        return TEX + "entity/end_crystal/" + fname(low).replace("endercrystal", "end_crystal")
    if low.startswith(TEX + "items/"): return TEX + "item/" + legacy_item(low[len(TEX + "items/"):])
    if low.startswith(TEX + "blocks/"): return TEX + "block/" + legacy_block(low[len(TEX + "blocks/"):])
    return name

def read_pack(path):
    files = {}
    if os.path.isdir(path):
        for root, _, names in os.walk(path):
            for n in names:
                full = os.path.join(root, n)
                rel = os.path.relpath(full, path).replace("\\", "/")
                with open(full, "rb") as fh: files[rel] = fh.read()
    else:
        with zipfile.ZipFile(path) as z:
            for info in z.infolist():
                if info.is_dir() or ".." in info.filename or info.filename.startswith("/"): continue
                files[info.filename] = z.read(info)
    return files

def clean_name(n):
    n = re.sub(r"\.zip$", "", n, flags=re.I)
    n = re.sub(r"§.", "", n)
    n = re.sub(r"[^A-Za-z0-9 _.!+-]", "", n).strip()
    return n or "Pack"

def slug(n):
    return re.sub(r"[^a-z0-9]+", "-", n.lower()).strip("-")[:40] or "pack"

def main():
    if len(sys.argv) < 3:
        print(__doc__); sys.exit(1)
    src, out = sys.argv[1], sys.argv[2]
    author = ""
    if "--author" in sys.argv:
        author = sys.argv[sys.argv.index("--author") + 1]
    os.makedirs(out, exist_ok=True)
    index_path = os.path.join(out, "index.json")
    index = {"version": 1, "styles": []}
    if os.path.exists(index_path):
        index = json.load(open(index_path, encoding="utf-8"))
    ids = {s["id"] for s in index["styles"]}
    hashes = {s.get("hash") for s in index["styles"]}
    added = 0
    for entry in sorted(os.listdir(src)):
        path = os.path.join(src, entry)
        if not (os.path.isdir(path) or entry.lower().endswith(".zip")): continue
        try:
            raw = read_pack(path)
        except Exception as e:
            print("skip", entry, e); continue
        legacy = any(k.lower().startswith((TEX + "items/", TEX + "blocks/", TEX + "models/armor/")) for k in raw)
        files = {}
        for k, v in raw.items():
            if not (k.lower().startswith("assets/") or "/assets/" in k.lower()): continue
            n = normalize(k, legacy)
            if n: files[n] = v
        name = clean_name(entry)
        for cat, rule in CATS:
            part = {k: v for k, v in files.items() if rule(k.lower())}
            if cat == "SKY":
                for r in sky_refs(part):
                    if r in files: part[r] = files[r]
            if not part or not any(k.lower().endswith(".png") for k in part): continue
            h = hashlib.sha1(b"".join(k.encode() + hashlib.sha1(v).digest() for k, v in sorted(part.items()))).hexdigest()[:16]
            if h in hashes: continue
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
                z.writestr("pack.mcmeta", META)
                for k, v in sorted(part.items()): z.writestr(k, v)
            data = buf.getvalue()
            if len(data) > (MAX_SKY if cat == "SKY" else MAX_STYLE):
                print("too big, skipped:", name, cat); continue
            sid = (cat.lower().replace("_", "-") + "-" + slug(name))[:80]
            base, n = sid, 2
            while sid in ids: sid = f"{base[:76]}-{n}"; n += 1
            rel = f"styles/{cat}/{sid}.zip"
            os.makedirs(os.path.join(out, "styles", cat), exist_ok=True)
            with open(os.path.join(out, rel), "wb") as fh: fh.write(data)
            index["styles"].append({"id": sid, "name": name, "category": cat, "author": author, "file": rel, "hash": h})
            ids.add(sid); hashes.add(h); added += 1
    with open(index_path, "w", encoding="utf-8") as fh:
        json.dump(index, fh, indent=1)
    per = {}
    for s in index["styles"]: per[s["category"]] = per.get(s["category"], 0) + 1
    print(f"{added} new styles, {len(index['styles'])} in total")
    for k in sorted(per): print(f"  {k:16} {per[k]}")

if __name__ == "__main__":
    main()
