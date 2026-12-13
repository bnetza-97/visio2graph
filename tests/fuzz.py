"""Damage Visio files at random and check that conversion never crashes and its output stays well-formed.

    python tests/fuzz.py 300 1 my_diagram.vsdx [more.vsdx ...]      # 300 damaged copies, random seed 1

Use it on your own drawings: every crash it finds is a bug in the tool, not in your file."""
import sys, os, io, json, math, random, zipfile, re, tempfile, traceback, collections, ipaddress
import xml.etree.ElementTree as ET
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
from visio2graph.app import run, write_outputs, build_state
from visio2graph.config import load_config
from visio2graph import export

BAD = ["", "abc", "NaN", "inf", "-inf", "-1e9", "1e309", "0", "-0.0", "#REF!", "1,5", " 12 ", "1e-320", "999999999999", "0x10", "TRUE", "None", "١٢", "1;2", "<&>"]
TEXTS = ["", " ", "\n\n", "10.0.0.300/33", "Vlan 99999999999", "Gi1/0/1-999", ".", ".256", "::", "1.2.3", "AS", "255.255.255.255/0", "a" * 5000,
         "</script><script>alert(1)</script>", "<!--", "ʼ\u2028\u2029\x0b", "'; DROP", "`x`: y", "Key: ", ": value", "IP: abc", "Mask: 255.0.255.0",
         "Po1 (Gi1/0/1-0)", "VLAN 20 10.1.20.0/24 10.1.21.0/24", "10.20.x.x /40", "red black rot schwarz", "MAC: zz:zz", "Speed: 10Gx", "((((", "Gateway: .1",
         "0.0.0.0", "fe80::1%eth0", "2001:db8::/129", "1/1/1/1/1/1", "\\\\", "💥🔥", "DMZ\nDMZ\nDMZ", "Model:\nS/N:\n", "x7", "7", "A", "a"]

def mutate(data, rng):
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        return data
    els = list(root.iter())
    for _ in range(rng.randint(1, 6)):
        kind = rng.random()
        cells = [e for e in els if e.tag.endswith('}Cell')]
        shapes = [e for e in els if e.tag.endswith('}Shape')]
        if kind < 0.35 and cells:
            c = rng.choice(cells); c.set(rng.choice(["V", "V", "F", "N"]), rng.choice(BAD))
        elif kind < 0.5 and shapes:
            s = rng.choice(shapes)
            for p in els:
                if s in list(p):
                    p.remove(s); break
        elif kind < 0.6 and shapes:
            s = rng.choice(shapes); s.set(rng.choice(["ID", "Master", "MasterShape", "Type"]), rng.choice(["0", "99999", "", "x", "Group", "Foreign", "-1"]))
        elif kind < 0.75:
            ts = [e for e in els if e.tag.endswith('}Text')]
            if ts:
                t = rng.choice(ts); t.text = rng.choice(TEXTS)
                for ch in list(t): t.remove(ch)
            elif shapes:
                ET.SubElement(rng.choice(shapes), '{http://schemas.microsoft.com/office/visio/2012/main}Text').text = rng.choice(TEXTS)
        elif kind < 0.85:
            cs = [e for e in els if e.tag.endswith('}Connect')]
            if cs:
                c = rng.choice(cs); c.set(rng.choice(["FromSheet", "ToSheet", "FromCell", "ToCell"]), rng.choice(["99999", "", "x", "BeginX", "EndY", "Controls.Row_1"]))
        elif kind < 0.93 and shapes:
            s = rng.choice(shapes)
            for p in els:
                if s in list(p):
                    p.append(s); break                      # the same shape twice
        else:
            rows = [e for e in els if e.tag.endswith('}Row') or e.tag.endswith('}Section')]
            if rows:
                r = rng.choice(rows)
                for p in els:
                    if r in list(p):
                        p.remove(r); break
    return ET.tostring(root, encoding='utf-8', xml_declaration=True)

def damaged_copy(src, dst, rng):
    with zipfile.ZipFile(src) as zi, zipfile.ZipFile(dst, 'w', zipfile.ZIP_DEFLATED) as zo:
        names = zi.namelist()
        targets = [n for n in names if re.search(r'visio/(pages/page\d+|masters/master\d+|pages/pages|masters/masters)\.xml$', n)]
        pick = set(rng.sample(targets, k=min(len(targets), rng.randint(1, 3))))
        drop = rng.choice(names) if rng.random() < 0.08 else None
        for n in names:
            if n == drop: continue
            data = zi.read(n)
            if n in pick:
                data = mutate(data, rng) if rng.random() > 0.04 else data[:rng.randint(0, len(data))]
            zo.writestr(n, data)

def check(res, cfg, out):
    g = res.graph
    problems = []
    for r in g.rels.values():
        if r["a"] not in g.nodes or r["b"] not in g.nodes: problems.append(f"rel {r['type']} to a missing node")
    for n in g.nodes.values():
        p = n["props"]
        if n["label"] == "IPAddress":
            ipaddress.ip_address(p["address"])
            if p.get("network") and ipaddress.ip_address(p["address"]) not in ipaddress.ip_network(p["network"]): problems.append(f"{p['address']} not in {p['network']}")
        if n["label"] == "Subnet": ipaddress.ip_network(p["cidr"])
        for k, v in p.items():
            if isinstance(v, float) and not math.isfinite(v): problems.append(f"{n['label']}.{k} = {v}")
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", k): problems.append(f"property name {k!r}")
    for r in g.rels.values():
        for k, v in r["props"].items():
            if isinstance(v, float) and not math.isfinite(v): problems.append(f"{r['type']}.{k} = {v}")
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", k): problems.append(f"property name {k!r}")
    state = write_outputs(res, cfg, out)
    json.dumps(state, allow_nan=False)
    ET.parse(os.path.join(out, "graph.graphml"))
    html = open(os.path.join(out, "report.html"), encoding="utf-8").read()
    body = html[html.index("window.DATA = "):]
    if body.count("</script>") != 1: problems.append("report: script block broken by content")
    cy = open(os.path.join(out, "neo4j", "import.cypher"), encoding="utf-8").read()
    if re.search(r":\s*(nan|inf|-inf)\b", cy): problems.append("cypher: non-finite number")
    return problems

if __name__ == "__main__":
    n, seed, files = int(sys.argv[1]), int(sys.argv[2]), sys.argv[3:]
    cfg = load_config(); rng = random.Random(seed)
    tmp = tempfile.mkdtemp(prefix="fuzz")
    stats = collections.Counter(); seen = collections.Counter()
    for i in range(n):
        src = rng.choice(files); dst = os.path.join(tmp, f"f{i}.vsdx")
        try:
            damaged_copy(src, dst, rng)
        except Exception:
            continue
        try:
            res = run([dst], cfg)
            stats["file rejected with a message" if res.errors else "converted"] += 1
            for p in check(res, cfg, os.path.join(tmp, "out")):
                stats["bad output"] += 1; seen[p[:70]] += 1
        except Exception as e:
            stats["CRASH"] += 1
            tb = traceback.extract_tb(e.__traceback__)[-1]
            key = f"{type(e).__name__}: {str(e)[:60]} @ {os.path.basename(tb.filename)}:{tb.lineno}"
            if not seen[key]:
                keep = os.path.join(tempfile.gettempdir(), f"fuzz_case_{len(seen)}.vsdx")
                os.replace(dst, keep)
                print("NEW", key, "->", keep)
            seen[key] += 1
        finally:
            if os.path.exists(dst): os.remove(dst)
    print(dict(stats))
    for k, v in seen.most_common(): print(f"  {v:4d} x {k}")
