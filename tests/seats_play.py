"""Play a whole co-op run through the protocol with a simple seeded policy.

Every reply of a co-op run is for one seat; the policy answers for that seat. It is not a good
player: it is there to walk through every kind of decision the protocol has.

Run it by hand for a batch:  python tests/seats_play.py 4 Ironclad Silent [--sturdy] [--bold] [--log DIR]
"""

import contextlib
import hashlib
import json
import os
import random
import sys
import threading

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from conftest import Game  # noqa: E402

# The host cannot play this event's minigame, in a single-player run either.
UNPLAYABLE_EVENTS = {"Crystal Sphere"}


def digest(reply):
    return hashlib.sha1(json.dumps(reply, sort_keys=True).encode()).hexdigest()[:12]


@contextlib.contextmanager
def deadline(game, seconds):
    """Kill the host when it does not answer in time, so that a hang fails the run instead of blocking it."""
    timer = threading.Timer(seconds, game.proc.kill)
    timer.start()
    try:
        yield
    finally:
        timer.cancel()


def choose(state, rng, bold=False):
    """The action the policy takes for the seat the reply is for: (action, args).

    bold: also drink and throw potions in a fight, and have cards removed in shops.
    """
    decision = state["decision"]
    seat = {"seat": state["seat"]}
    # With more than two seats, what is aimed at another player must say at which.
    others = [p["seat"] for p in state["players"] if p["seat"] != state["seat"] and p["alive"]]

    if decision == "map_select":
        node = rng.choice(state["choices"])
        return "select_map_node", {**seat, "col": node["col"], "row": node["row"]}

    if decision == "combat_play":
        enemies = state["enemies"]  # none while a boss changes form
        potions = state["player"]["potions"]
        if bold and potions and rng.random() < 0.15:
            potion = rng.choice(potions)
            args = {**seat, "potion_index": potion["index"]}
            if potion.get("target_type") == "AnyEnemy" and enemies:
                args["target_index"] = rng.choice(enemies)["index"]
            if potion.get("target_type") in ("AnyPlayer", "AnyAlly") and others and (len(others) > 1 or rng.random() < 0.5):
                args["target_seat"] = rng.choice(others)
            return "use_potion", args
        playable = [c for c in state["hand"] if c.get("can_play") and c.get("cost", 0) <= state["energy"]
                    and (enemies or c.get("target_type") != "AnyEnemy")]
        if not playable:
            return "end_turn", seat
        card = playable[0]
        args = {**seat, "card_index": card["index"]}
        if card.get("target_type") == "AnyEnemy":
            args["target_index"] = rng.choice(enemies)["index"]
        if card.get("target_type") == "AnyAlly" and len(others) > 1:
            args["target_seat"] = rng.choice(others)
        return "play_card", args

    if decision == "event_choice":
        if state.get("event_name") in UNPLAYABLE_EVENTS:
            return "leave_room", seat
        unlocked = [o for o in state["options"] if not o.get("is_locked")]
        if not unlocked:
            return "leave_room", seat
        return "choose_option", {**seat, "option_index": rng.choice(unlocked)["index"]}

    if decision == "rest_site":
        enabled = [o for o in state["options"] if o.get("is_enabled", True)]
        if not enabled:
            return "leave_room", seat
        chosen = rng.choice(enabled)
        args = {**seat, "option_index": chosen["index"]}
        if chosen.get("option_id") == "MEND" and len(others) > 1:
            args["target_seat"] = rng.choice(others)
        return "choose_option", args

    if decision == "card_reward":
        if state.get("can_skip") and rng.random() < 0.2:
            return "skip_card_reward", seat
        return "select_card_reward", {**seat, "card_index": rng.randrange(len(state["cards"]))}

    if decision == "bundle_select":
        return "select_bundle", {**seat, "bundle_index": rng.randrange(len(state["bundles"]))}

    if decision == "card_select":
        count = max(state.get("min_select", 1), 1)
        if not state["cards"]:
            return "skip_select", seat
        picked = rng.sample(range(len(state["cards"])), min(count, len(state["cards"])))
        return "select_cards", {**seat, "indices": ",".join(str(i) for i in sorted(picked))}

    if decision == "shop":
        gold = state["player"]["gold"]
        if bold and (state.get("card_removal_cost") or gold + 1) <= gold and rng.random() < 0.3:
            return "remove_card", seat
        for kind, action, key in (("relics", "buy_relic", "relic_index"), ("cards", "buy_card", "card_index"),
                                  ("potions", "buy_potion", "potion_index")):
            stocked = [e for e in state[kind] if e.get("is_stocked") and e["cost"] <= gold]
            if stocked and rng.random() < 0.5:
                return action, {**seat, key: rng.choice(stocked)["index"]}
        return "leave_room", seat

    if decision == "treasure":
        if rng.random() < 0.1:
            return "skip_relic", seat
        return "pick_relic", {**seat, "relic_index": rng.randrange(len(state["relics"]))}

    if decision == "unknown":
        return "proceed", seat

    raise RuntimeError(f"Unsupported decision: {decision!r}")


def play(game, characters, seed, sturdy=False, bold=False, max_steps=6000, policy_seed=None, on_step=None):
    """Play one co-op run to its end. Returns a summary; raises when the host errs or the run stalls.

    sturdy: give every player so many hit points that the party lives through all three acts.
    bold: see choose. What the host refuses of it is listed under "refused".
    """
    rng = random.Random(policy_seed if policy_seed is not None else seed)
    state = game.start_seats(characters, seed=seed)
    if sturdy:
        for seat in range(len(characters)):
            game.send({"cmd": "set_player", "seat": seat, "hp": 9999, "max_hp": 9999})
        state = game.decision(state["seat"])

    seen, trace, refused, same = set(), [], [], 0
    last_key = None
    for step in range(max_steps):
        if state.get("type") != "decision":
            raise RuntimeError(f"step {step}: {json.dumps(state)[:600]}")
        decision = state["decision"]
        seen.add(decision)
        if decision == "game_over":
            return {"victory": state["victory"], "steps": step, "act": state["act"], "floor": state["floor"],
                    "decisions": sorted(seen), "trace": trace, "refused": refused}

        key = digest({k: v for k, v in state.items() if k != "context"})
        same = same + 1 if key == last_key else 0
        last_key = key
        if same > 20:
            raise RuntimeError(f"step {step}: stuck at {decision} for seat {state['seat']}: {json.dumps(state)[:600]}")

        action, args = choose(state, rng, bold)
        if on_step:
            on_step(step, state, action, args)
        with deadline(game, 60):
            state = game.act(action, **args)
        trace.append((action, json.dumps(args, sort_keys=True), digest(state)))
        # A refused purchase (potion slots full, ...) must not loop: the policy then leaves.
        if state.get("type") == "error" and action in ("buy_card", "buy_relic", "buy_potion", "remove_card"):
            refused.append((action, state["message"]))
            state = game.act("leave_room", seat=args["seat"])
        # Nor must a potion that cannot be used now: it is thrown away.
        elif state.get("type") == "error" and action == "use_potion":
            refused.append((action, state["message"]))
            state = game.act("discard_potion", seat=args["seat"], potion_index=args["potion_index"])
    raise RuntimeError(f"no end after {max_steps} steps")


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    sturdy, bold = "--sturdy" in sys.argv, "--bold" in sys.argv
    log_dir = sys.argv[sys.argv.index("--log") + 1] if "--log" in sys.argv else None
    if log_dir:
        args.remove(log_dir)
    runs, characters = int(args[0]), args[1:]
    completed = 0
    for i in range(runs):
        seed = f"seats_{'_'.join(characters)}_{i}"
        log = open(os.path.join(log_dir, f"{seed}.log"), "w") if log_dir else None
        game = Game(stderr=log) if log else Game()
        try:
            result = play(game, characters, seed, sturdy=sturdy, bold=bold)
            completed += 1
            print(f"{seed}: {'VICTORY' if result['victory'] else 'DEFEAT'} act {result['act']} floor {result['floor']} "
                  f"in {result['steps']} steps; decisions: {', '.join(result['decisions'])}", flush=True)
            for action, message in sorted(set(result["refused"])):
                print(f"    refused {action}: {message}", flush=True)
        except Exception as error:  # a batch reports every run
            print(f"{seed}: FAILED {error}", flush=True)
        finally:
            game.close()
            if log:
                log.close()
    print(f"Completed: {completed}/{runs}")


if __name__ == "__main__":
    main()
