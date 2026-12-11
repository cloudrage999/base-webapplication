"""Extract the RLC message structures from the text of the NSC V900 RLC specification into backend/app/rlc_definitions.py.
Usage: python3 tools/rlc_extract.py <spec.txt>   (the generated file is committed; the spec is not needed at runtime)"""
import re, sys, json, pprint

SKIP = re.compile(r"^(Tehran Stock Exchange Page|Public Message Specifications|NSC V900 Series|Field Occ\.|Headers$|Issuing application|\s*$)")
FIELD = re.compile(r"^(\w+) (?:(\d+) )?([XNB9]) (\d+) (\d+)(?: (.*))?$")
FIELD_NOPOS = re.compile(r"^(\w+) (?:(\d+) )?([XNB9]) (\d+) ([A-Za-z].*)$")
AGG = re.compile(r"^([A-Z]\w*) (?:(\d+) )?(\d+) ([A-Za-z].*?)(?: \d+)?$")
HEAD = re.compile(r"^ RLC-([0-9A-Z]+(?:/[0-9A-Z]+)?) – (.+)$")


def glossary_components(lines):
    comp, i, n = {}, 0, len(lines)
    start = 2300
    while i < n:
        m = re.match(r"^(\w+) \(aggregate\)$", lines[i]) if i > start else None
        if m:
            name, i, got, on = m.group(1), i + 1, [], False
            while i < n and not re.match(r"^\w+ (\(aggregate\)|[XNB9]\(\d+\))$", lines[i]):
                if "Components of the aggregate" in lines[i]:
                    on = True
                elif on:
                    b = re.match(r"^• ?(\w+) \(", lines[i])
                    if b:
                        got.append(b.group(1))
                    elif got and re.match(r"^\w+ \(", lines[i]):
                        on = False                      # the unbulleted "see also" entries that follow the component list
                i += 1
            comp[name] = got
            continue
        i += 1
    return comp


# aggregates whose glossary entry lists no components (IFt + QMt<n>)
FALLBACK = {"AHPhaGrcSea": 3}   # last component printed without its bullet in the spec


def parse_rows(block):
    rows = []
    for l in block:
        if SKIP.match(l):
            continue
        m = FIELD.match(l)
        if m:
            rows.append({"name": m[1], "occ": int(m[2] or 1), "type": m[3] if m[3] != "9" else "N", "length": int(m[5]) if False else int(m[4]), "pos": int(m[5]), "desc": (m[6] or "").strip()})
            continue
        m = FIELD_NOPOS.match(l)
        if m:
            rows.append({"name": m[1], "occ": int(m[2] or 1), "type": m[3] if m[3] != "9" else "N", "length": int(m[4]), "pos": None, "desc": m[5].strip()})
            continue
        m = AGG.match(l)
        if m and not l.startswith(("Message", "Minimum", "Maximum")):
            rows.append({"name": m[1], "occ": int(m[2] or 1), "agg": True, "pos": int(m[3]), "desc": (m[4] or "").strip()})
    return rows


def nest(rows, comps):
    out, i = [], 0

    def take(i):
        r = dict(rows[i]); i += 1
        if r.get("agg"):
            want, kids = len(comps.get(r["name"], [])), []
            want = FALLBACK.get(r["name"], want)
            if want == 0 and i < len(rows) and rows[i]["pos"] == r["pos"] and rows[i]["name"] == "IFt":
                want = 2                       # no component list in the glossary: the IFt / QMt<n> amount pair
            while want > 0 and i < len(rows):
                k, i = take(i)
                kids.append(k)
                if k["name"] != "Filler":
                    want -= 1
            # trailing fillers that sit inside the aggregate's stride
            while i < len(rows) and rows[i]["name"] == "Filler" and kids and rows[i]["pos"] == max(_end(k) for k in kids) + 1 and r["occ"] > 1:
                k, i = take(i); kids.append(k)
            r["children"] = kids
        return r, i
    while i < len(rows):
        r, i = take(i)
        out.append(r)
    return out


def _end(f):
    if f.get("pos") is None:
        return 0
    if f.get("agg"):
        return max([_end(c) for c in f["children"]] or [f["pos"] - 1])
    return f["pos"] + f["length"] - 1


def finish(f):
    if f.get("agg"):
        nxt = f["pos"]
        for c in f["children"]:
            if c.get("pos") is None:
                c["pos"] = nxt
            finish(c)
            nxt = _end(c) + 1
        f["length"] = max(_end(c) for c in f["children"]) - f["pos"] + 1 if f["children"] else 0
        f["type"] = "A"
    return f


def main(path, out):
    lines = open(path, encoding="utf-8").read().split("\n")
    comps = glossary_components(lines)
    heads = [(i, HEAD.match(l)) for i, l in enumerate(lines) if HEAD.match(l) and 150 < i < 2300]
    msgs = {}
    for k, (i, m) in enumerate(heads):
        end = heads[k + 1][0] if k + 1 < len(heads) else 2300
        blk = lines[i + 1:end]
        stop = next((j for j, l in enumerate(blk) if l.startswith(("Processing rules", "Transmission"))), len(blk))
        blk = blk[:stop]
        ml = [re.match(r"^(Minimum |Maximum )?[Mm]essage length (\d+)", l) for l in blk]
        ln = {"Minimum ": None, "Maximum ": None, None: None}
        for x in ml:
            if x:
                ln[x.group(1)] = int(x.group(2))
        rows = parse_rows(blk)
        fields = [finish(f) for f in nest(rows, comps)]
        codes = m.group(1).split("/")
        iss = next((l.split(":", 1)[1].strip() for l in blk if l.startswith("Issuing application")), "")
        iss = iss or next((l.split(":", 1)[1].strip() for l in lines[i:i + 4] if l.startswith("Issuing application")), "")
        for c in codes:
            msgs[c] = {"title": m.group(2).title().replace("Tcs", "TCS"), "issuer": iss, "length": ln[None], "min": ln["Minimum "], "max": ln["Maximum "], "fields": fields}
    apply_overrides(msgs)
    hdr = [f for f in finish_header(lines)]
    with open(out, "w", encoding="utf-8") as fh:
        fh.write('"""GENERATED by tools/rlc_extract.py from the NSC V900 RLC specification v2.0 (TSE) -- do not edit by hand."""\n')
        fh.write("HEADER_SIZE = 84\nHEADER = " + pprint.pformat(hdr, width=140) + "\nMESSAGES = " + pprint.pformat(msgs, width=140) + "\n")
    return msgs


def apply_overrides(msgs):
    """Corrections that come from the current hub/CAP code and differ from the printed specification.
    5J: QTotCap.QMt is 18 bytes (spec: 13) and XTickPdr, almost always empty, shrinks from 7 to 2 bytes, so XTickPdr moves
    from position 125 to 130 and the total message length is unchanged."""
    for f in msgs["5J"]["fields"]:
        if f["name"] == "QTotCap":
            q = next(c for c in f["children"] if c["name"] == "QMt")
            q["length"], f["length"] = 18, 19
        elif f["name"] == "XTickPdr":
            f["length"], f["pos"] = 2, 130


def finish_header(lines):
    h = []
    for l in lines[152:176]:
        m = FIELD.match(l)
        if m:
            h.append({"name": m[1], "type": m[3], "length": int(m[4]), "pos": int(m[5]), "desc": m[6] or "", "occ": 1})
    h.append({"name": "DEvenRLC", "type": "N", "length": 8, "pos": 39, "desc": "Date of RLC event", "occ": 1}) if not any(f["name"] == "DEvenRLC" for f in h) else None
    return sorted(h, key=lambda f: f["pos"])


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "backend/app/rlc_definitions.py")
