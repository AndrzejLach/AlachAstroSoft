"""Write web/js/constellations.js: the IAU constellation boundaries as a compact lookup table.

The table is Skyfield's (skyfield/data/constellations.npz, from Roman 1987, CDS VI/42): a grid of
B1875 RA (hours) x Dec (deg) cells, each naming a constellation. Rows are run-length encoded.
Run rarely, after a Skyfield upgrade: ``uv run python scripts/build_constellations.py``.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import skyfield

# IAU abbreviation -> name as an imager would read it
NAMES = {
    "And": "Andromeda",
    "Ant": "Antlia",
    "Aps": "Apus",
    "Aql": "Aquila",
    "Aqr": "Aquarius",
    "Ara": "Ara",
    "Ari": "Aries",
    "Aur": "Auriga",
    "Boo": "Boötes",
    "CMa": "Canis Major",
    "CMi": "Canis Minor",
    "CVn": "Canes Venatici",
    "Cae": "Caelum",
    "Cam": "Camelopardalis",
    "Cap": "Capricornus",
    "Car": "Carina",
    "Cas": "Cassiopeia",
    "Cen": "Centaurus",
    "Cep": "Cepheus",
    "Cet": "Cetus",
    "Cha": "Chamaeleon",
    "Cir": "Circinus",
    "Cnc": "Cancer",
    "Col": "Columba",
    "Com": "Coma Berenices",
    "CrA": "Corona Australis",
    "CrB": "Corona Borealis",
    "Crt": "Crater",
    "Cru": "Crux",
    "Crv": "Corvus",
    "Cyg": "Cygnus",
    "Del": "Delphinus",
    "Dor": "Dorado",
    "Dra": "Draco",
    "Equ": "Equuleus",
    "Eri": "Eridanus",
    "For": "Fornax",
    "Gem": "Gemini",
    "Gru": "Grus",
    "Her": "Hercules",
    "Hor": "Horologium",
    "Hya": "Hydra",
    "Hyi": "Hydrus",
    "Ind": "Indus",
    "LMi": "Leo Minor",
    "Lac": "Lacerta",
    "Leo": "Leo",
    "Lep": "Lepus",
    "Lib": "Libra",
    "Lup": "Lupus",
    "Lyn": "Lynx",
    "Lyr": "Lyra",
    "Men": "Mensa",
    "Mic": "Microscopium",
    "Mon": "Monoceros",
    "Mus": "Musca",
    "Nor": "Norma",
    "Oct": "Octans",
    "Oph": "Ophiuchus",
    "Ori": "Orion",
    "Pav": "Pavo",
    "Peg": "Pegasus",
    "Per": "Perseus",
    "Phe": "Phoenix",
    "Pic": "Pictor",
    "PsA": "Piscis Austrinus",
    "Psc": "Pisces",
    "Pup": "Puppis",
    "Pyx": "Pyxis",
    "Ret": "Reticulum",
    "Scl": "Sculptor",
    "Sco": "Scorpius",
    "Sct": "Scutum",
    "Ser": "Serpens",
    "Sex": "Sextans",
    "Sge": "Sagitta",
    "Sgr": "Sagittarius",
    "Tau": "Taurus",
    "Tel": "Telescopium",
    "TrA": "Triangulum Australe",
    "Tri": "Triangulum",
    "Tuc": "Tucana",
    "UMa": "Ursa Major",
    "UMi": "Ursa Minor",
    "Vel": "Vela",
    "Vir": "Virgo",
    "Vol": "Volans",
    "Vul": "Vulpecula",
}


def main() -> None:
    d = np.load(Path(skyfield.__file__).parent / "data" / "constellations.npz")
    abbr = [str(a) for a in d["indexed_abbreviations"]]
    rows = []
    for row in d["radec_to_index"]:
        runs: list[int] = []
        prev, n = int(row[0]), 0
        for v in row:
            if int(v) == prev:
                n += 1
            else:
                runs += [prev, n]
                prev, n = int(v), 1
        runs += [prev, n]
        rows.append(runs)
    data = {
        "ra": [round(float(x), 6) for x in d["sorted_ra"]],
        "dec": [round(float(x), 6) for x in d["sorted_dec"]],
        "names": [NAMES[a] for a in abbr],
        "rows": rows,
    }
    out = Path(__file__).resolve().parents[1] / "web" / "js" / "constellations.js"
    out.write_text(
        "// IAU constellation boundaries (Roman 1987, CDS VI/42) as Skyfield's B1875 lookup grid,\n"
        "// rows run-length"
        " encoded [index, count, ...]. Made by scripts/build_constellations.py.\n"
        f"window.CONSTELLATIONS={json.dumps(data, separators=(',', ':'))};\n",
        encoding="utf-8",
    )
    print(f"{out}: {out.stat().st_size} bytes")


if __name__ == "__main__":
    main()
