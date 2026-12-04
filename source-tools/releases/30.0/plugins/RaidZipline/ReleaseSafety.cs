using System.Numerics;
namespace RaidZipline;
public static class ReleaseSafety
{
 public static bool Finite(Vector3 p)=>float.IsFinite(p.X)&&float.IsFinite(p.Y)&&float.IsFinite(p.Z);
 public static IEnumerable<float> Backtrack(float current,float mount,float length)
 {
  if(!float.IsFinite(current)||!float.IsFinite(mount)||!float.IsFinite(length)||length<1||current<0||current>1||mount<0||mount>1)yield break;
  int steps=Math.Clamp((int)MathF.Ceiling(MathF.Abs(current-mount)*length/8),1,4096);
  for(int i=0;i<=steps;i++)yield return current+(mount-current)*((float)i/steps);
 }
 public static bool Select(IEnumerable<Vector3> candidates,Func<Vector3,bool> freshClear,out Vector3 safe)
 {
  safe=default;
  foreach(var at in candidates)if(Finite(at)&&freshClear(at)){safe=at;return true;}
  return false;
 }
 public static bool SameIdentity(bool valid,uint actual,uint saved)=>valid&&actual==saved;
 public static Vector3 Anchor(Vector3 rope,float hullMaxZ)=>rope-new Vector3(0,0,hullMaxZ+2);
 public static bool Path(Vector3 from,Vector3 to,float height,Func<Vector3,Vector3,bool> clear,Func<Vector3,Vector3,bool> headClear)
 {
  if(!float.IsFinite(from.X)||!float.IsFinite(from.Y)||!float.IsFinite(from.Z)||!float.IsFinite(to.X)||!float.IsFinite(to.Y)||!float.IsFinite(to.Z)||!float.IsFinite(height)||height<72)return false;
  if(clear(from,from))return clear(to,to)&&clear(from,to);
  // Embedded feet can only escape upward locally, never fall farther into terrain or teleport to an endpoint.
  if(to.Z<=from.Z||to.Z-from.Z>96||new Vector2(to.X-from.X,to.Y-from.Y).Length()>64)return false;
  var head=new Vector3(0,0,height+2);
  if(!headClear(from+head,to+head))return false;
  int steps=(int)MathF.Ceiling(Vector3.Distance(from,to)/2);bool exited=false;Vector3 prior=from;
  for(int i=1;i<=steps;i++){
   Vector3 at=Vector3.Lerp(from,to,(float)i/steps);bool free=clear(at,at);
   if(exited&&(!free||!clear(prior,at)))return false;
   exited|=free;prior=at;
  }
  return exited;
 }
}
