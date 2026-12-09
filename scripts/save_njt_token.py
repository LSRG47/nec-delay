import json, pathlib, sys
raw = sys.stdin.read()
try:
    d = json.loads(raw)
except ValueError:
    sys.exit("Not JSON: " + (raw[:300] if " " in raw else f"<{len(raw)} chars>"))
tok = next((v for k, v in d.items() if "token" in k.lower() and isinstance(v, str) and v), None)
print({k: ("<hidden>" if "token" in k.lower() else v) for k, v in d.items()})
if not tok:
    sys.exit("No token in response")
env = pathlib.Path(".env")
keep = [l for l in (env.read_text().splitlines() if env.exists() else []) if not l.startswith("NJT_TOKEN=")]
env.write_text("\n".join(keep + [f"NJT_TOKEN={tok}"]) + "\n")
print("Saved NJT_TOKEN to .env")
