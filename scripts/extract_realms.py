#!/usr/bin/env python3
"""Extract realm names from realm.json (a JSON array of realm objects)."""
import json
import sys

INPUT = sys.argv[1] if len(sys.argv) > 1 else "realm.json"

with open(INPUT) as f:
    data = json.load(f)

if not isinstance(data, list):
    sys.exit(f"Expected a JSON array at top level, got {type(data).__name__}")

# Build a list of (index, realm_name) for every object in the array.
realms = []
for idx, obj in enumerate(data):
    realm_name = obj.get("realm") if isinstance(obj, dict) else None
    realms.append((idx, realm_name))

# Print results
for idx, realm_name in realms:
    print(f"{idx},{realm_name}")

print(f"\nTotal objects: {len(realms)}", file=sys.stderr)
