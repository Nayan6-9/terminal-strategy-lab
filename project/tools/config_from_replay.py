#!/usr/bin/env python3
"""Extract the exact game-config (unitInformation) embedded in a Terminal .replay.

C1 replays embed the full config the engine ran with. Give it a PLAYGROUND replay and it prints the
authoritative stats (the only reliable source for the special competition, since the public docs +
the 6-year-old starter-kit config both disagree with the live game). Usage:
  python3 tools/config_from_replay.py <replay> [--json out.json]
"""
import sys, json, argparse

def find_unit_info(obj, depth=0):
    if depth > 6: return None
    if isinstance(obj, dict):
        if "unitInformation" in obj: return obj["unitInformation"]
        for v in obj.values():
            r = find_unit_info(v, depth+1)
            if r: return r
    if isinstance(obj, list):
        for v in obj:
            r = find_unit_info(v, depth+1)
            if r: return r
    return None

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("replay")
    ap.add_argument("--json", help="write the full config json here (for use as configs/*.json)")
    args = ap.parse_args()
    ui = full = None
    for line in open(args.replay):
        line = line.strip()
        if not line: continue
        try: rec = json.loads(line)
        except Exception: continue
        ui = find_unit_info(rec)
        if ui:
            full = rec
            break
    if not ui:
        print("no unitInformation found in replay"); sys.exit(1)
    names = ["Wall","Support","Turret","Scout","Demolisher","Interceptor"]
    print(f"{'unit':12} {'HP':>5} {'cost':>5} {'dmgW':>5} {'dmgT':>5} {'range':>6} {'shld/u':>7} {'shRng':>6}  | upgrade")
    for i,u in enumerate(ui[:6]):
        up = u.get("upgrade",{})
        cost = u.get("cost1", u.get("cost2"))
        upinfo = f"HP{up.get('startHealth','-')} cost{up.get('cost1','-')} rng{up.get('attackRange','-')} dmg{up.get('attackDamageWalker','-')} shld{up.get('shieldPerUnit','-')} +{up.get('shieldBonusPerY','-')}Y"
        print(f"{names[i]:12} {str(u.get('startHealth')):>5} {str(cost):>5} "
              f"{str(u.get('attackDamageWalker','-')):>5} {str(u.get('attackDamageTower','-')):>5} "
              f"{str(u.get('attackRange','-')):>6} {str(u.get('shieldPerUnit','-')):>7} {str(u.get('shieldRange','-')):>6}  | {upinfo}")
    if args.json:
        # write a full config json (reuse the replay's config record if it looks like a config, else wrap)
        cfg = full if "unitInformation" in full else {"unitInformation": ui}
        json.dump(cfg, open(args.json,"w"), indent=1)
        print(f"\nwrote {args.json}")

if __name__ == "__main__":
    main()
