"""Score only structured propositions. No scoring data goes to the platform."""
import json
from pathlib import Path


def score(name, drafts):
    targets = json.loads(Path(__file__).with_name("expectations.json").read_text())[name]
    found = []
    supplemental = []
    for draft in drafts:
        rule = draft.get("rule", {})
        path = draft["target_ref"]
        if not path.startswith("/api/"):
            supplemental.append(draft["title"])
            continue
        method, = draft["methods"]
        if rule.get("kind")=="guard":
            found.append([method,path,rule["condition"],rule["http_status"]])
        elif rule.get("kind")=="state":
            found.append([method,path,rule["value"]])
        else:
            found.append([method,path,draft["summary"]])
    missing = list(targets)
    extras = []
    for item in found:
        if item in missing:
            missing.remove(item)
        else:
            extras.append(item)
    return {"expected":len(targets), "matched":len(targets)-len(missing), "missing":missing,
            "additional":extras, "other_candidates":supplemental}
