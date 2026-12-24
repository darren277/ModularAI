"""Turn DDXPlus into starting odds, symptom rates and test patients for compare_patients.py.

  python make_patients.py FOLDER

FOLDER holds release_evidences.json, release_validate_patients.zip and
release_test_patients.zip from https://doi.org/10.6084/m9.figshare.22687585
Rates come from the validation patients and test patients come from the test file.
"""
import ast
import csv
import io
import json
import sys
import zipfile
from pathlib import Path
from random import Random

HERE = Path(__file__).parent
OPENER = "E_66"  # significant shortness of breath
CONDITIONS = {  # DDXPlus name: (short name, dangerous to miss)
    "Pulmonary embolism": ("Pulmonary embolism", True),
    "Pneumonia": ("Pneumonia", False),
    "Acute pulmonary edema": ("Acute pulmonary edema", True),
    "Possible NSTEMI / STEMI": ("Heart attack", True),
    "Bronchospasm / acute asthma exacerbation": ("Asthma attack", False),
    "Acute COPD exacerbation / infection": ("COPD flare-up", False),
    "Spontaneous pneumothorax": ("Spontaneous pneumothorax", True),
    "Panic attack": ("Panic attack", False)}
# Yes/no questions a clinician might ask. The rash questions are left out on purpose:
# every DDXPlus pneumonia patient has a rash, which is a quirk of the data.
QUESTIONS = ("E_53 E_220 E_151 E_196 E_106 E_214 E_201 E_77 E_21 E_123 E_5 E_105 E_79 E_118 E_104 E_116 E_124 "
             "E_157 E_81 E_111 E_218 E_67 E_217 E_91 E_94 E_34 E_109 E_110 E_45 E_155 E_50 E_148").split()


def patients(archive):
    with zipfile.ZipFile(archive) as z, z.open(z.namelist()[0]) as raw:
        for row in csv.DictReader(io.TextIOWrapper(raw, encoding="utf-8")):
            if row["PATHOLOGY"] in CONDITIONS and row["INITIAL_EVIDENCE"] == OPENER:
                has = set(ast.literal_eval(row["EVIDENCES"]))
                yield dict(age=int(row["AGE"]), sex=row["SEX"], condition=CONDITIONS[row["PATHOLOGY"]][0],
                           yes=[q for q in QUESTIONS if q in has])


def main():
    folder = Path(sys.argv[1])
    evidence = json.loads((folder / "release_evidences.json").read_text(encoding="utf-8"))
    names = [short for short, _ in CONDITIONS.values()]
    known = list(patients(folder / "release_validate_patients.zip"))
    groups = {c: [p for p in known if p["condition"] == c] for c in names}
    # Half a patient is added each way so that no rate is exactly 0 or 1.
    rate = lambda group, test: round((sum(map(test, group)) + .5) / (len(group) + 1), 4)
    test = list(patients(folder / "release_test_patients.zip"))
    Random(7).shuffle(test)
    data = dict(
        source="DDXPlus (English), Fansi Tchango et al., CC-BY, doi.org/10.6084/m9.figshare.22687585",
        complaint="significant shortness of breath", dangerous=[s for s, d in CONDITIONS.values() if d],
        questions={q: evidence[q]["question_en"] for q in QUESTIONS},
        odds={c: round(len(groups[c]) / len(known), 4) for c in names},
        rates={q: {c: rate(groups[c], lambda p: q in p["yes"]) for c in names} for q in QUESTIONS},
        aged_50_or_over={c: rate(groups[c], lambda p: p["age"] >= 50) for c in names},
        patients=[dict(id=i, **p) for i, p in enumerate(test, 1)])
    (HERE / "patients.json").write_text(json.dumps(data, indent=0) + "\n", encoding="utf-8")
    print(f"{len(known)} patients for rates, {len(test)} for testing")


if __name__ == "__main__":
    main()
