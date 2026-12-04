# RaidZipline private prototype

Standalone CounterStrikeSharp plugin, independent of Debug and PrivateV24Control.
Restricted to dedicated port 27016 and df_spaceport_v261 / df_spaceport_v262.
No map, economy, damage hooks, global convars, client assets or public-server changes.

The 11 actor endpoint pairs are copied verbatim from the read-only inventory
E:/df-zipline-readonly-20261106/endpoints.csv. Source spline start/end labels do not
imply original DF direction restrictions. Both directions are implemented.

Press E within 36 units of rope at player grip height (48 above feet).
Mounting near either endpoint automatically carries you to the OTHER endpoint,
away from the closest endpoint, regardless of view direction. No keys are needed.
Optional vertical W/S or horizontal screen-relative A/D latch a new direction.
Speed is 220 units/second; reaching the destination automatically dismounts.
Jump bails early. A small horizontal view-direction push (60 units/second) steps
off without a downward launch. The first descent after dismount is limited to
100 units/second and its tracked fall velocity cleared until landing. This avoids
zipline fall damage without global god mode, health restoration, or damage hooks.
Ground contact ends protection; subsequent ordinary falls are unaffected.

Riding temporarily uses FLY, with tick-authoritative position on the straight
endpoint segment and normal solidity. Official CSS hull traces prevent wall
traversal. Sag and player animations are not modeled. Platform clearance and
actual gentle landings require human testing. Original movement types restore
on bail, death, disconnect, round/map reset and unload. Landing state does not
transfer to replacement pawns. Unloading clears landing protection, so do not
unload while players are in a protected descent.

Console-only css_zipline_status reports readiness and active riders.
Mount/dismount records appear in ordinary CSS logging. No beams or native pointer
writes are used.

Build with the private server's exact API directory:
dotnet build plugins/Zipline -c Release -p:CSS_API_DIR=/path/to/api
dotnet run --project plugins/Zipline/tests -c Release

329 pure-core checks cover inventory validation, projection, bidirectional
travel/clamping, vertical mapping, horizontal camera-relative mapping, nearest-end automatic direction, gentle velocity caps and view vectors. Live input, client prediction, collision clearances, and actual fall
damage require Lucas to test. Loading a DLL is not proof of those mechanics.

Mount availability uses a 36-unit (about 1 metre) radius from the rope to player grip. In range, show plain center text “Press E to ride zipline”, refreshed at most every 1.5 seconds. No HTML panels or center alerts. Mount clears the prompt; leaving range stops refresh and lets text expire.

0.2.2 disables the center prompt and empty clear message after observed alerts / question-mark glyph. Native instructor hint is not enabled yet. css_zipline_status additionally reports current HP, closest rope segment point/distance and landing state per player. 36-unit range has not been enlarged.

0.2.3 authorized update: interaction distance is 36 units between the closest points of the feet-to-eye body segment and the finite rope segment, including rounded endpoint reach. Eye height follows the pawn view offset (crouch-aware, clamped 24..72). No fixed grip-height restriction. Riding offset remains unchanged. Native instructor-server-hint event prototype uses use_binding / +use with custom Ride zipline caption, per-client delivery, stop-on-mount/leave/reset, no sound. Client rendering still needs verification. !zipline_plain toggles a plain ASCII chat fallback, also used if native event creation fails. No center text, alerts or empty-string clears.

0.2.5 latest behavior supersedes gentle descent. Speed 385 units/second (1.75x original). Dismount simply releases under normal gravity, without descent speed cap or horizontal push. Jump mid-ride deliberately bails with normal fall damage. Automatic endpoint / safety release retains first-landing fall tracking protection but does not alter gravity or velocity during descent. Normal unrelated falls remain unchanged.

0.2.6 feedback update: body-segment mount radius enlarged to 60 units, hang origin 78 units below rope, horizontal view-directed step-off push 160 units/sec. Normal gravity, speed 385, jump bail normal fall damage unchanged. Log every detected Use rising edge including outside range, nearest rope/distance/projection, cooldown/move state; log blocked mount and premature collision safety releases.
Mesh endpoint audit read actual world-baked IndustrialSlipRope spline FBX vertex arrays for all 11 ropes. Projection extents differ from old spline endpoints by only 0.20..0.28 units at either end, NOT 1-2 metres. Therefore no invented extension was applied. Early release can be hull obstruction rather than bad endpoints, now explicitly logged with t. Visual placement mismatch against v261 still requires live matching.

0.2.7 authorized noclip riding: MOVETYPE_NOCLIP throughout ride; no swept hull blocking along route or initial mount. Restore saved walking movetypes on jump/end. Before restoration, test normal player-solid hull, search nearby clear offsets plus rope endpoints and last verified clear position / boarding origin, and choose nearest tested clear candidate. Do not restore inside solid if none is clear. Speed385 reach60 hang78 push160 unchanged. No CQ or other plugin changes.

0.2.8 changes initialization only. Exact dedicated -port 27016 launch identity is mandatory immediately.
Missing/zero/unreadable runtime hostport defers initialization for at most 60 checks at 0.5-second server timer intervals.
No tick, map, disconnect, round, command or pawn-touching callbacks are registered while waiting.
An explicit nonzero port mismatch fails closed immediately; timeout stays inactive until plugin reload.
Both launch and runtime identity are re-read immediately before callback installation.
Unload cancels pending initialization. No restart, team, respawn, inventory, loadout, ammo or acquisition changes.
The coldload failure proves the old combined guard failed, not which input was missing.
Offline tests exercise policy readiness, delayed availability, timeout, malformed/public/duplicate launch arguments and mismatches.
Timer scheduling, real startup convar availability and client behavior remain live-unverified.
