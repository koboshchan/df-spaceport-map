using CounterStrikeSharp.API;
using CounterStrikeSharp.API.Core;
using CounterStrikeSharp.API.Core.Capabilities;
using CounterStrikeSharp.API.Modules.Cvars;
using CounterStrikeSharp.API.Modules.Utils;
using Microsoft.Extensions.Logging;
using N=System.Numerics.Vector3;
using V=CounterStrikeSharp.API.Modules.Utils.Vector;
namespace RaidZipline;
public sealed class ZiplinePlugin:BasePlugin
{
 public override string ModuleName=>"RaidZipline";
 public override string ModuleVersion=>"0.3.0-spaceport-bridge";
 static readonly PluginCapability<Func<bool>> CapBridgeBroken=new("raid:bridge_broken");
 public override string ModuleAuthor=>"koboshchan";
 const float Speed=385,MountRadius=72,Hang=78,PushSpeed=160;
 readonly Dictionary<int,Ride> rides=new();
 readonly Dictionary<int,PlayerButtons> previous=new();
 readonly Dictionary<int,CCSPlayerPawn> landing=new();
 readonly Dictionary<int,float> cooldown=new();
 readonly Dictionary<int,Release> releases=new();
 Rope[] ropes=[];
 sealed record Ride(CCSPlayerPawn Pawn,Rope Rope,float T,float Direction,MoveType_t Move,MoveType_t Actual,N Safe,CollisionState Collision,N Mins,N Maxs,float MountT,uint Identity,N MountSafe,bool Releasing=false);
 sealed record CollisionState(byte Flags,SolidType_t Type,byte Group,byte Physics,byte AttributeGroup,ulong As,ulong With,ulong Exclude);
 sealed record Release(Ride Ride,float Z,float Yaw,bool Push,bool Protect,float Ready);
 static V Vec(N v)=>new(v.X,v.Y,v.Z);
 static N Pos(V v)=>new(v.X,v.Y,v.Z);
 bool initialized, stopped, safetyBlocked;
 CounterStrikeSharp.API.Modules.Timers.Timer? initializationTimer;
 int initializationAttempts;
 static bool PrivateLaunch()=>File.Exists("/proc/1/cmdline") &&
  PrivatePortPolicy.IsPrivateLaunch(File.ReadAllText("/proc/1/cmdline"));
 int? ReadHostPort()
 {
  try{return ConVar<int>.Find("hostport")?.Value;}
  catch(Exception ex){Logger.LogWarning("Zipline hostport read unavailable ({Type})",ex.GetType().Name);return null;}
 }
 static bool MapAllowed()=>PrivatePortPolicy.MapAllowed(Server.MapName);
 // API provenance CSS379 f58e383b, Generated/Schema/Classes/{CBaseModelEntity,CCollisionProperty}.g.cs:
 // Collision.Mins/Maxs are native collision extents. CBaseEntity.cs AbsOrigin returns scene-node origin.
 // https://github.com/roflmuffin/CounterStrikeSharp/blob/f58e383b0553be16c0f8c6dd68a8194de17691e9/managed/CounterStrikeSharp.API/Generated/Schema/Classes/CCollisionProperty.g.cs
 // This mount test uses actual current player hull only, NOT Hull()'s standing release envelope.
 static bool IsDynamicBridgeMap()
 {
  var map=Server.MapName??"";
  if(map.StartsWith("kobosh_dfcs_spaceport",StringComparison.OrdinalIgnoreCase))return true;
  if(!map.StartsWith("df_spaceport_release",StringComparison.OrdinalIgnoreCase))return false;
  var rest=map.Substring("df_spaceport_release".Length);
  int us=rest.IndexOf('_');
  return int.TryParse(us>0?rest.Substring(0,us):rest,out int major)&&major>=30;
 }
 static bool IsBridgeBroken()
 {
  try{var fn=CapBridgeBroken.Get();return fn!=null&&fn();}
  catch{return false;}
 }
 static bool IsRopeActive(Rope r)
 {
  if(string.IsNullOrEmpty(r.BridgeState))return true;
  if(!IsDynamicBridgeMap())return false;
  bool broken=IsBridgeBroken();
  return r.BridgeState.Equals(broken?"broken":"intact",StringComparison.OrdinalIgnoreCase);
 }
 ConnectorBox[] connectors=Array.Empty<ConnectorBox>();
 (Rope Rope,float T,double Distance,bool Connector) NearestMount(CCSPlayerPawn pawn,N feet)
 {
  N min=feet+Pos(pawn.Collision.Mins),max=feet+Pos(pawn.Collision.Maxs);
  return ropes.Where(IsRopeActive).Select(r=>{var n=RopeReach.Nearest(r,min,max);
   bool connector=Server.MapName=="df_spaceport_v266"&&connectors.Any(b=>b.RopeId==r.Id&&b.Intersects(min,max));
   return(Rope:r,n.T,n.Distance,Connector:connector);
  }).OrderByDescending(x=>x.Connector||RopeReach.Allowed(x.Distance)).ThenBy(x=>x.Distance).First();
 }

 public override void Load(bool hotReload)
 {
  if(!PrivateLaunch())throw new InvalidOperationException("Zipline requires exact dedicated launch port 27016");
  var port=ReadHostPort();
  var decision=PrivatePortPolicy.Evaluate(true,port,0);
  if(decision==PortDecision.Reject)throw new InvalidOperationException($"Zipline refuses runtime hostport {port}");
  if(decision==PortDecision.Ready){Initialize();return;}
  Logger.LogWarning("Zipline waiting for authoritative hostport, observed {Port}; no gameplay hooks active",port);
  initializationTimer=AddTimer(0.5f,()=>{
   if(stopped){initializationTimer?.Kill();initializationTimer=null;return;}
   var observed=ReadHostPort();
   var next=PrivatePortPolicy.Evaluate(PrivateLaunch(),observed,++initializationAttempts);
   if(next==PortDecision.Wait)return;
   initializationTimer?.Kill();initializationTimer=null;
   if(next==PortDecision.Reject){
    stopped=true;
    Logger.LogError("Zipline initialization refused/timed out after {Attempts} checks; hostport={Port}; gameplay inactive",initializationAttempts,observed);
    return;
   }
   try{Initialize();}
   catch(Exception ex){stopped=true;Logger.LogError(ex,"Zipline deferred initialization failed");}
  },CounterStrikeSharp.API.Modules.Timers.TimerFlags.REPEAT);
 }
 void Initialize()
 {
  if(stopped||initialized)return;
  // Re-read both authorities immediately before installing any gameplay callbacks.
  if(!PrivateLaunch()||ReadHostPort()!=27016)throw new InvalidOperationException("Zipline private identity changed before initialization");
  using var s=GetType().Assembly.GetManifestResourceStream("Zipline.Endpoints.json")!;
  ropes=Rope.Read(s);
  using var connectorStream=GetType().Assembly.GetManifestResourceStream("Zipline.ConnectorBoxes.json")!;
  connectors=ConnectorReach.Read(connectorStream,ropes);
  RegisterListener<Listeners.OnTick>(Tick);
  RegisterListener<Listeners.OnClientDisconnect>(slot=>{Drop(slot,false);previous.Remove(slot);cooldown.Remove(slot);landing.Remove(slot);releases.Remove(slot);});
  RegisterListener<Listeners.OnMapStart>(map=>Reset());
  RegisterEventHandler<EventRoundStart>((e,i)=>{Reset();return HookResult.Continue;});
  AddCommand("css_zipline_status","Console-only zipline state",(p,c)=>{
   if(p!=null)return;
   c.ReplyToCommand($"RaidZipline {ModuleVersion} map={Server.MapName} enabled={MapAllowed()} bridge={(IsDynamicBridgeMap()?(IsBridgeBroken()?"broken":"intact"):"static")} activeRopes={ropes.Count(IsRopeActive)}/{ropes.Length} riders={rides.Count} releasePending={releases.Count} speed={Speed} radius={MountRadius} connectors={connectors.Length} connectorExpansion=18 safetyBlocked={safetyBlocked}");
   foreach(var player in Utilities.GetPlayers())
   {
    var pawn=player.PlayerPawn.Value;
    if(pawn?.AbsOrigin==null)continue;
    var feet=Pos(pawn.AbsOrigin);
    var near=NearestMount(pawn,feet);
    c.ReplyToCommand($"slot={player.Slot} hp={pawn.Health} nearest={near.Rope.Id} t={near.T:F4} hullDistance={near.Distance:F2} connector={near.Connector} move={pawn.MoveType} actual={pawn.ActualMoveType} collision={Snapshot(pawn)} flags={pawn.Flags} feet={feet} range={MountRadius} prompt=disabled landing={landing.ContainsKey(player.Slot)}");
   }
   foreach(var r in rides)c.ReplyToCommand($"slot={r.Key} rope={r.Value.Rope.Id} t={r.Value.T:F4}");
  });
  AddCommand("css_zipline_release_audit","Console-only native read-only endpoint hull audit",(p,c)=>{
   if(p!=null||!MapAllowed())return;
   foreach(var player in Utilities.GetPlayers()){
    var pawn=player.PlayerPawn.Value;if(pawn==null||!pawn.IsValid||pawn.AbsOrigin==null)continue;
    var h=Hull(pawn);int clear=0;
    foreach(var rope in ropes)foreach(float t in new float[]{0,1}){
     N old=rope.At(t)-new N(0,0,Hang);N adjusted=rope.At(t)-new N(0,0,h.Max.Z+2);
     bool a=Clear(pawn,old,old,h.Min,h.Max),b=Clear(pawn,adjusted,adjusted,h.Min,h.Max);if(b)clear++;
     c.ReplyToCommand($"rope={rope.Id} t={t} oldClear={a} adjustedClear={b} adjustedDeltaZ={adjusted.Z-old.Z:F2} hullMin={h.Min} hullMax={h.Max}");
    }
    c.ReplyToCommand($"READONLY slot={player.Slot} endpointAdjustedClear={clear}/22 noTeleport=true noImpulse=true");
   }
  });
  AddCommand("css_zipline_fallback_audit","Console-only read-only bounded backtrack search audit",(p,c)=>{
   if(p!=null||!MapAllowed())return;
   foreach(var player in Utilities.GetPlayers()){
    var pawn=player.PlayerPawn.Value;if(pawn==null||!pawn.IsValid||pawn.AbsOrigin==null)continue;
    var h=Hull(pawn);int found=0;
    foreach(var rope in ropes)foreach(float end in new float[]{0,1}){
     int probes=0;N destination=default;float chosen=-1;
     // Hypothetical mount at opposite end, no cached player positions or motion used.
     foreach(float t in ReleaseSafety.Backtrack(end,1-end,rope.Length)){
      probes++;var at=ReleaseSafety.Anchor(rope.At(t),h.Max.Z);
      if(Clear(pawn,at,at,h.Min,h.Max)){destination=at;chosen=t;found++;break;}
     }
     c.ReplyToCommand($"READONLY rope={rope.Id} from={end} to={1-end} probes={probes} found={chosen>=0} chosenT={chosen} destination={destination} noTeleport=true noImpulse=true");
    }
    c.ReplyToCommand($"READONLY slot={player.Slot} boundedBacktrackFound={found}/22 hypotheticalOppositeEndMount=true doesNotProveAllRidePositions=true");
   }
  });
  initialized=true;
  Logger.LogInformation("RaidZipline ready with {Count} ropes, private 27016 only",ropes.Length);
 }
 void Reset(){
  // Use the same clearance/fallback path for pending releases and lifecycle cleanup, never an impulse.
  foreach(var q in releases.ToArray())if(!rides.ContainsKey(q.Key))rides[q.Key]=q.Value.Ride;
  releases.Clear();foreach(int slot in rides.Keys.ToArray())Drop(slot,false);
  releases.Clear();previous.Clear();cooldown.Clear();landing.Clear();
 }
 public override void Unload(bool hotReload){stopped=true;initializationTimer?.Kill();initializationTimer=null;if(initialized)Reset();initialized=false;}
 void Mode(CCSPlayerPawn p,MoveType_t m,MoveType_t a)
 {
  // Both are separate live schema fields; actual is not a managed value cache.
  p.MoveType=m;p.ActualMoveType=a;
  Utilities.SetStateChanged(p,"CBaseEntity","m_MoveType");
 }
 CollisionState Snapshot(CCSPlayerPawn p)
 {
  var c=p.Collision;var a=c.CollisionAttribute;
  return new(c.SolidFlags,c.SolidType,c.CollisionGroup,c.EnablePhysics,a.CollisionGroup,a.InteractsAs,a.InteractsWith,a.InteractsExclude);
 }
 void Restore(Ride r)
 {
  var p=r.Pawn;Mode(p,r.Move,r.Actual);
  var c=p.Collision;var a=c.CollisionAttribute;var s=r.Collision;
  c.SolidFlags=s.Flags;c.SolidType=s.Type;c.CollisionGroup=s.Group;c.EnablePhysics=s.Physics;
  a.CollisionGroup=s.AttributeGroup;a.InteractsAs=s.As;a.InteractsWith=s.With;a.InteractsExclude=s.Exclude;
  Utilities.SetStateChanged(p,"CBaseModelEntity","m_Collision");
 }
 bool Restored(Ride r)=>r.Pawn.MoveType==r.Move && r.Pawn.ActualMoveType==r.Actual && Snapshot(r.Pawn)==r.Collision;
 (N Min,N Max) Hull(CCSPlayerPawn p)
 {
  var min=Pos(p.Collision.Mins);var max=Pos(p.Collision.Maxs);
  // Include the actual hull and the full standing envelope, never the old undersized 15x70 box.
  return(N.Min(min,new N(-16,-16,0)),N.Max(max,new N(16,16,72)));
 }
 bool Clear(CCSPlayerPawn pawn,N from,N to,N? mins=null,N? maxs=null)
 {
  var h=Hull(pawn);
  var result=Trace.TraceHullShape(Vec(from),Vec(to),Vec(mins??h.Min),Vec(maxs??h.Max),pawn,
   new TraceOptions{InteractsAs=Contents.Player,InteractsWith=Masks.PlayerSolid});
  // In CSS379 IsAllSolid is backed by m_bStartInSolid. Reject both startsolid and any contact.
  return !result.IsAllSolid && float.IsFinite(result.Fraction) && result.Fraction>=0.9999f;
 }
 bool Path(Ride r,N from,N to)
 {
  bool Check(N a,N b)=>Clear(r.Pawn,a,b,r.Mins,r.Maxs);
  bool HeadClear(N a,N b){
   var ray=Trace.TraceEndShape(Vec(a),Vec(b),r.Pawn,new TraceOptions{InteractsAs=Contents.Player,InteractsWith=Masks.PlayerSolid});
   return !ray.IsAllSolid&&float.IsFinite(ray.Fraction)&&ray.Fraction>=0.9999f;
  }
  return ReleaseSafety.Path(from,to,r.Maxs.Z,Check,HeadClear);
 }
 bool Recover(Ride r,out N safe)
 {
  N origin=Pos(r.Pawn.AbsOrigin!);safe=origin;
  if(Clear(r.Pawn,origin,origin,r.Mins,r.Maxs))return true;
  N anchor=ReleaseSafety.Anchor(r.Rope.At(r.T),r.Maxs.Z);
  var candidates=new List<N>{anchor};
  foreach(float z in new float[]{2,4,8,16,24,32,48,64,80,96})candidates.Add(origin+new N(0,0,z));
  foreach(float radius in new float[]{8,16,32,64})foreach(float z in new float[]{8,16,32,64})
   for(int k=0;k<8;k++){float angle=k*MathF.PI/4;candidates.Add(origin+new N(radius*MathF.Cos(angle),radius*MathF.Sin(angle),z));}
  foreach(N at in candidates.OrderBy(x=>N.DistanceSquared(x,origin)))
   if(Clear(r.Pawn,at,at,r.Mins,r.Maxs)&&Path(r,origin,at)){safe=at;return true;}
  return false; // no distant endpoints, stale safe spot, origin-zero fallback, or through-ceiling teleport
 }
 bool Identity(Ride r)=>r.Pawn.IsValid&&ReleaseSafety.SameIdentity(true,r.Pawn.EntityHandle.Raw,r.Identity);
 bool Fallback(Ride r,out N safe)
 {
  safe=default;if(!Identity(r)||r.Pawn.AbsOrigin==null)return false;
  // Sample only the current-to-mount segment, never beyond either bound. Every destination gets a fresh native standing-hull test.
  var candidates=ReleaseSafety.Backtrack(r.T,r.MountT,r.Rope.Length)
   .Select(t=>ReleaseSafety.Anchor(r.Rope.At(t),r.Maxs.Z)).Concat(new[]{r.Safe,r.MountSafe});
  return ReleaseSafety.Select(candidates,at=>Clear(r.Pawn,at,at,r.Mins,r.Maxs),out safe);
 }
 void NoClear(int slot,Ride r)
 {
  // A moving obstacle can invalidate every previously verified position. Do not invent a teleport destination or keep freezing in noclip.
  safetyBlocked=true;
  if(Identity(r))Restore(r);
  rides.Remove(slot);releases.Remove(slot);landing.Remove(slot);cooldown[slot]=Server.CurrentTime+1;
  Logger.LogCritical("Zipline FAILSAFE NO CLEAR DESTINATION slot={Slot} rope={Id}; local/backtrack/last/mount all freshly blocked. Restored original movement/collision in place, no teleport/no push/no freeze; mounts disabled pending review",slot,r.Rope.Id);
 }
 void Drop(int slot,bool release,bool protect=true)
 {
  if(!rides.TryGetValue(slot,out var r))return;
  var p=r.Pawn;
  if(!Identity(r)){rides.Remove(slot);return;}
  if(p.Health<=0||p.AbsOrigin==null){Restore(r);rides.Remove(slot);return;}
  N before=Pos(p.AbsOrigin);float z=p.AbsVelocity.Z;
  bool fallback=false;
  if(!Recover(r,out var safe)){
   fallback=true;
   if(!Fallback(r,out safe)){NoClear(slot,r);return;}
  }
  // Destination is tested again immediately before teleport, including saved positions.
  if(!Clear(p,safe,safe,r.Mins,r.Maxs)){NoClear(slot,r);return;}
  if(N.DistanceSquared(before,safe)>0.0001f)p.Teleport(Vec(safe),null,new V(0,0,0));
  if(!Clear(p,Pos(p.AbsOrigin),Pos(p.AbsOrigin),r.Mins,r.Maxs)){NoClear(slot,r);return;}
  Restore(r); // restore WALK and exact saved collision state BEFORE any velocity
  rides.Remove(slot);cooldown[slot]=Server.CurrentTime+0.65f;
  releases[slot]=new(r,z,p.EyeAngles.Y,release&&!fallback,protect,Server.CurrentTime+2*Server.TickInterval);
  Logger.LogInformation("Zipline release restored slot={Slot} rope={Id} delta={Delta} hullMin={Min} hullMax={Max} pushPending={Push}",slot,r.Rope.Id,safe-before,r.Mins,r.Maxs,release&&!fallback);
 }
 void FinishRelease(int slot,CCSPlayerPawn pawn)
 {
  if(!releases.TryGetValue(slot,out var q)||Server.CurrentTime<q.Ready)return;
  releases.Remove(slot);var r=q.Ride;
  if(!pawn.IsValid||pawn.EntityHandle.Raw!=r.Identity||pawn.Health<=0||pawn.AbsOrigin==null)return;
  N origin=Pos(pawn.AbsOrigin);
  if(!Restored(r)||pawn.MoveType==MoveType_t.MOVETYPE_NOCLIP||!Clear(pawn,origin,origin,r.Mins,r.Maxs)){
   Logger.LogWarning("Zipline release push CANCELLED after physics tick slot={Slot}; collision/state/hull failed",slot);
   if(Recover(r,out var safe)||Fallback(r,out safe)){
    if(Clear(pawn,safe,safe,r.Mins,r.Maxs)){pawn.Teleport(Vec(safe),null,new V(0,0,0));Restore(r);}else NoClear(slot,r);
   }else NoClear(slot,r);return;
  }
  if(!q.Push)return;
  // Also sweep the first two physics ticks in push direction before applying a flat impulse.
  N velocity=Rope.ReleaseVelocity(q.Yaw,PushSpeed,q.Z);
  if(!Clear(pawn,origin,origin+new N(velocity.X,velocity.Y,0)*2*Server.TickInterval,r.Mins,r.Maxs)){
   Logger.LogInformation("Zipline release push withheld by forward hull slot={Slot}",slot);return;
  }
  if(q.Protect)landing[slot]=pawn;else landing.Remove(slot);
  if(pawn.MovementServices is {} movement)new CPlayer_MovementServices_Humanoid(movement.Handle).FallVelocity=0;
  // Preserve current post-physics Z, not stale noclip Z; no positive/negative Z impulse is added.
  velocity.Z=pawn.AbsVelocity.Z;
  pawn.Teleport(null,null,Vec(velocity));
  Logger.LogInformation("Zipline release push verified slot={Slot} velocity={Velocity} zeroAddedZ=true",slot,velocity);
 }
 void Tick()
 {
  if(!MapAllowed()){if(rides.Count>0||landing.Count>0||releases.Count>0)Reset();return;}
  foreach(var player in Utilities.GetPlayers())
  {
   int slot=player.Slot;
   var pawn=player.PlayerPawn.Value;
   if(pawn==null||!pawn.IsValid||!player.PawnIsAlive||pawn.AbsOrigin==null)
   {Drop(slot,false);previous.Remove(slot);landing.Remove(slot);releases.Remove(slot);continue;}
   if(landing.TryGetValue(slot,out var landingPawn))
   {
    if(landingPawn.Handle!=pawn.Handle)landing.Remove(slot);
    else
    {
     if(pawn.MovementServices is {} movement)
      new CPlayer_MovementServices_Humanoid(movement.Handle).FallVelocity=0;
     if((pawn.Flags & (uint)PlayerFlags.FL_ONGROUND)!=0)landing.Remove(slot);

    }
   }
   FinishRelease(slot,pawn);
   if(releases.ContainsKey(slot))continue;
   var buttons=player.Buttons;
   previous.TryGetValue(slot,out var old);previous[slot]=buttons;
   bool Press(PlayerButtons b)=>(buttons&b)!=0&&(old&b)==0;
   if(Press(PlayerButtons.Use))
   {
    var feetUse=Pos(pawn.AbsOrigin);
    var n=NearestMount(pawn,feetUse);
    Logger.LogInformation("Rope USE slot={Slot} rope={Rope} hullDistance={Distance:F2} t={T:F4} radius={Radius} move={Move} cooldown={Cooldown} riding={Riding}",slot,n.Rope.Id,n.Distance,n.T,MountRadius,pawn.MoveType,cooldown.GetValueOrDefault(slot)-Server.CurrentTime,rides.ContainsKey(slot));
   }
   if(rides.TryGetValue(slot,out var ride))
   {
    if(ride.Identity!=pawn.EntityHandle.Raw||!IsRopeActive(ride.Rope)){Drop(slot,false);continue;}
    if(ride.Releasing){Drop(slot,true);continue;}
    if(Press(PlayerButtons.Jump)||Press(PlayerButtons.Use)){Drop(slot,true,!Press(PlayerButtons.Jump));continue;}
    // Initial auto-direction is fixed for the entire ride; no movement key can reverse it.
    float direction=ride.Direction;
    float next=ride.Rope.Advance(ride.T,direction,Speed,Server.TickInterval);
    N target=ride.Rope.At(next)-new N(0,0,Hang);
    // Ride is intentionally noclip as in 0.11; standing-hull gates belong to release, not travel.
    pawn.Teleport(Vec(target),null,new V(0,0,0));
    rides[slot]=ride with{T=next,Safe=Clear(pawn,target,target,ride.Mins,ride.Maxs)?target:ride.Safe};
    if(next<=0||next>=1)Drop(slot,true);
    continue;
   }
   if(safetyBlocked || pawn.MoveType!=MoveType_t.MOVETYPE_WALK || pawn.ActualMoveType!=MoveType_t.MOVETYPE_WALK ||
      cooldown.GetValueOrDefault(slot)>Server.CurrentTime){continue;}
   N feet=Pos(pawn.AbsOrigin);
   var near=NearestMount(pawn,feet);
   if(!near.Connector&&!RopeReach.Allowed(near.Distance)){continue;}
   if(!Press(PlayerButtons.Use))continue;
   N mount=near.Rope.At(near.T)-new N(0,0,Hang);
   // No standing-hull mount veto: rope anchors/connectors can overlap the normal hull during noclip riding.
   rides[slot]=new Ride(pawn,near.Rope,near.T,near.Rope.AutoDirection(near.T),pawn.MoveType,pawn.ActualMoveType,Pos(pawn.AbsOrigin),Snapshot(pawn),Hull(pawn).Min,Hull(pawn).Max,near.T,pawn.EntityHandle.Raw,feet);
   landing.Remove(slot);
   Mode(pawn,MoveType_t.MOVETYPE_NOCLIP,MoveType_t.MOVETYPE_NOCLIP);
   pawn.Teleport(Vec(mount),null,new V(0,0,0));
   Logger.LogInformation("Zipline mount slot={Slot} rope={Id} t={T}",slot,near.Rope.Id,near.T);
  }
 }
}
