# CLAUDE.md

## Testing Requirements

Any code change MUST pass a full regression test before claiming completion:

```bash
# Run 5 games per character, ALL must complete (0 crashes/stuck)
for char in Ironclad Silent Defect Regent Necrobinder; do
    STS2_GAME_DIR="$HOME/Library/Application Support/Steam/steamapps/common/Slay the Spire 2/SlayTheSpire2.app/Contents/Resources/data_sts2_macos_arm64" python3 python/play_full_run.py 5 "$char" 2>&1 | grep -E "Wins|Completed"
do
```

Expected: `Completed: 5/5` for every character.

## Localization

- Always use the game's official Chinese translations (from `localization_zhs/`)
- Never invent translations — look them up
- All user-facing strings must go through `t(en, zh)` for bilingual support
- Template variables like `{Damage}`, `{Block}`, `{MaxHp}` must be resolved to actual values before display

## Build

```bash
~/.dotnet-arm64/dotnet build src/Sts2Headless/Sts2Headless.csproj
```

## Key Architecture

- `src/Sts2Headless/RunSimulator.cs` — game lifecycle, decision point detection, state serialization
- `src/Sts2Headless/Program.cs` — JSON command router
- `src/Sts2Headless/MissingGodotObjectPatches.cs` — makes model code (events, monsters, cards...) skip calls on Godot objects that do not exist headless
- `src/GodotStubs/` — replacement GodotSharp.dll (no-op Godot types)
- `python/play.py` — interactive terminal player
- `python/play_full_run.py` — batch testing tool
- `lib/` — game DLLs (not in repo, copied by setup.sh)
- `localization_eng/`, `localization_zhs/` — bilingual loc data

## Conventions

- **Event completion**: trust `localEvent.IsFinished`. Never gate on "option count unchanged after a choice" — events legitimately loop on the same page (Slippery Bridge Hold On) and post-selection continuations (heal/enchant/add-card) often run on the same options page; force-finishing kills them silently.
- **Async selection continuations**: any path whose effect can open a card_select / card_reward / bundle (event option, shop relic pickup, etc.) must run on `Task.Run(...)` and yield as soon as `_cardSelector.HasPending` / `HasPendingReward` / `_pendingBundles != null` appears. The Task completes naturally once the external `select_cards` feeds the selector's TCS. Reference shape: `DoChooseOption`, `DoBuyRelic`.
- **DynamicVar preview during serialization**: `UpdateDynamicVarPreview` mutates the live card. Bracket reads with `ClearPreview` **before and after** — leaving the card in preview state corrupts subsequent play actions (Momentum Strike `PlayCardAction` failure).

## Protocol notes

- `card_select` decision uses key `cards` (not `options`) and action `select_cards` with comma-separated `indices`.
- `AnyEnemy` cards/potions require `target_index` when ≥2 enemies are alive; with a single alive enemy the adapter auto-targets.
- Next to the (translated) name of a card, enemy, power, relic or potion a reply gives the game's id, so a program
  need not read the name: cards `CARD.*` (and `upgraded`), enemies `MONSTER.*`, powers `POWER.*`, relics `RELIC.*`,
  potions `POTION.*`. Orbs and Osty have no id in replies yet.
- Every potion a reply lists has `can_use`: whether the player may use it right now (the game's rule for the
  potion's "use" button: a potion for fights only in a fight, one that works by itself never, none once the
  player is dead or has ended the turn). `use_potion` on a potion with `can_use: false` is refused; the potion stays.
- `{"cmd":"list_ids"}` (no run needed) answers `{"type":"ids","ids":[...],"intents":[...]}`: every id the game has of
  those five kinds (every model type, so test dummies and pets too), sorted, and the kinds of enemy intent as
  replies spell them in `intents[].type` (`Attack`, `DebuffStrong`...).

### Co-op: several seats in one process

A run with several players ("seats") is started with `{"cmd":"start_run","characters":["Ironclad","Silent"],"seed":"s"}`.
With `character` (one player) nothing below applies and replies are what they always were. Code: `RunSimulator.Seats.cs`,
`SeatsNetService.cs`; tests: `tests/test_two_seats*.py`; a whole-run driver: `tests/seats_play.py`.
The tests are for two seats; three seats work the same way and have been played through whole runs.

- **Every reply is for one seat** and adds three keys: `seat` (whose decision this is), `seats_to_act` (every seat that
  has a decision now), `players` (one entry per seat: the usual player summary plus `seat`, `alive`, and in a fight
  `energy`, `max_energy`, `hand`, `powers`, `draw_pile_count`, `discard_pile_count`, `ended_turn`).
- **Every action names its seat** in `args` (`"seat": 1`). Without it the action is for the seat of the last reply.
- **Which seat the reply is for**: the acting seat while it still has something to decide, else the lowest seat that
  has. `{"cmd":"get_decision","seat":k}` shows seat k's decision and changes nothing; a seat with nothing to decide
  gets `"decision":"waiting"`. When no seat has a decision the party moves on by itself (leaves the room, next turn).
- Seats may act in any order. Nothing is decided for a seat except by the game's own dice.
- **Map**: `select_map_node` is a vote, shown in `votes` (per seat `{col,row}` or null). A seat may vote again until
  the last seat has voted; then the party moves, to a node the game draws among the votes.
- **Fight**: each seat plays its own hand and ends its own turn; the enemies move when every living seat has ended
  (`undo_end_turn` takes it back before that). A seat that ended its turn, or is dead, is refused. While a seat has a
  card choice open in a fight, the other seats' fight actions are refused ("Seat k has a choice to make first").
- **Targets among players**: `target_seat` for `AnyAlly` cards and `AnyPlayer`/`AnyAlly` potions. `AnyAlly` excludes
  the user and is automatic while only one other player is alive; `AnyPlayer` defaults to the user.
- **Events**: each seat answers its own copy (`choose_option`). A shared event has `shared: true` and `votes`; it
  goes on once every seat has voted, with an option the game draws among the votes, applied to every player.
- **Rewards**: after a fight each seat gets its own `card_reward`; gold, potions and relics are taken for it.
- **Rest site**: one `choose_option` per seat. `MEND` heals another player (`target_seat`, automatic with two seats).
  `leave_room` passes. **Shop**: every seat has its own stock and gold; `leave_room` when done.
  The party leaves a room when every seat is done with it.
- **Treasure**: decision `treasure` with `relics` and `picks`; `pick_relic {relic_index}` or `skip_relic` per seat.
  When all have picked, the next reply carries `relics_awarded` (`seat`, `relic`, `how`) once.
- **Death**: a dead player has `alive: false`, is not in `seats_to_act`, and is back with 1 hp after the fight.
  `game_over` comes when every player is dead (`victory: false`) or the act 3 boss is beaten (`victory: true`).
- Debug commands `set_player` and `set_draw_order` take `seat`.
